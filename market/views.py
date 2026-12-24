# market/views.py
import math
import time
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.contrib import messages
from rest_framework import status
from rest_framework.authentication import TokenAuthentication, SessionAuthentication
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from main.models import MainPlansLayout
from services.PanelManager import PanelManager
from services.currency import get_live_usdt_rate, convert_toman_to_usd
from .models import Order, MarketerProfile, PlanTier, PlanBuilderSettings
from .oxapay import create_oxapay_invoice
from .pricing import get_user_discount_info
from .services import OrderService, PaymentProcessingService


# ============================================================
# Custom Plan Builder APIs (Web, Android, Windows)
# ============================================================

class PlanBuilderConfigAPIView(APIView):
    """
    GET /market/api/v1/builder-config/
    Returns active tiers, slider limits, and logged-in user's discount info.
    """
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request):
        limits = PlanBuilderSettings.get_solo()
        tiers = PlanTier.objects.filter(is_active=True).order_by('sort_order', 'id')
        discount_info = get_user_discount_info(request.user)

        tiers_data = [
            {
                "id": t.id,
                "name": t.name,
                "slug": t.slug,
                "description": t.description,
                "is_popular": t.is_popular,
                "base_price": int(t.base_price),
                "price_per_gb": int(t.price_per_gb),
                "price_per_day": int(t.price_per_day),
                "price_per_extra_device": int(t.price_per_extra_device),
                "allow_unlimited_volume": t.allow_unlimited_volume,
                "unlimited_volume_price": int(t.unlimited_volume_price),
                "unlimited_volume_max_days": t.unlimited_volume_max_days,
                "allow_unlimited_duration": t.allow_unlimited_duration,
                "unlimited_duration_price": int(t.unlimited_duration_price),
            }
            for t in tiers
        ]

        return Response({
            "tiers": tiers_data,
            "limits": {
                "min_volume_gb": limits.min_volume_gb,
                "max_volume_gb": limits.max_volume_gb,
                "volume_step_gb": limits.volume_step_gb,
                "min_duration_days": limits.min_duration_days,
                "max_duration_days": limits.max_duration_days,
                "min_devices": limits.min_devices,
                "max_devices": limits.max_devices,
            },
            "user_discount": {
                "rate": float(discount_info["rate"]),
                "source": discount_info["source"],
                "label": discount_info["label"],
            },
        }, status=status.HTTP_200_OK)


class CreateCustomOrderAPIView(APIView):
    """
    POST /market/api/v1/create-order/
    Body: {
        "tier": "pro",
        "volume_gb": 200,      # 0 for unlimited
        "duration_days": 45,   # 0 for unlimited
        "max_devices": 2,
        "gateway_name": "oxapay"  # optional: oxapay, zarinpal, market
    }
    """
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        tier_slug = request.data.get("tier")
        volume_gb = request.data.get("volume_gb")
        duration_days = request.data.get("duration_days")
        max_devices = request.data.get("max_devices", 1)
        gateway_name = request.data.get("gateway_name", Order.GatewayChoices.OXAPAY)

        if not tier_slug or volume_gb is None or duration_days is None:
            return Response(
                {"error": "tier, volume_gb, and duration_days are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        order, error = OrderService.create_custom_order(
            user=request.user,
            tier_slug=tier_slug,
            volume_gb=volume_gb,
            duration_days=duration_days,
            max_devices=max_devices,
            gateway_name=gateway_name,
        )

        if error:
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)

        payment_url = None
        if gateway_name == Order.GatewayChoices.OXAPAY and order.final_amount > 0:
            invoice = create_oxapay_invoice(
                order_id=str(order.id),
                toman_amount=float(order.final_amount),
                description=order.plan_summary or f"Order #{order.id}",
            )
            if invoice:
                order.authority = invoice.get("track_id")
                order.save()
                payment_url = invoice.get("pay_url")

        return Response({
            "message": "Order created successfully.",
            "order": {
                "id": str(order.id),
                "summary": order.plan_summary,
                "plan_price": int(order.plan_price),
                "discount_amount": int(order.discount_amount),
                "final_amount": int(order.final_amount),
                "final_amount_formatted": f"{int(order.final_amount):,}",
                "status": order.status,
                "gateway_name": order.gateway_name,
            },
            "payment_url": payment_url,
        }, status=status.HTTP_201_CREATED)


# ============================================================
# Web Views (Checkout, Payment Callback, Referral Validation)
# ============================================================

@login_required
def checkout_view(request, plan_id):
    plan = get_object_or_404(MainPlansLayout, id=plan_id)
    username = request.user.username

    user_info = PanelManager.get_user_info(username)

    current_data_gb = 0
    current_expire_timestamp = 0
    current_remaining_days = 0
    now_timestamp = int(time.time())

    if user_info and isinstance(user_info, dict):
        used_bytes = user_info.get('used_traffic', 0) or 0
        limit_bytes = user_info.get('data_limit', 0) or 0
        remaining_bytes = max(0, limit_bytes - used_bytes)
        current_data_gb = round(remaining_bytes / (1024 ** 3), 2)

        current_expire_timestamp = user_info.get('expire') or 0
        if current_expire_timestamp > now_timestamp:
            remaining_seconds = current_expire_timestamp - now_timestamp
            current_remaining_days = math.ceil(remaining_seconds / 86400)

    final_data_gb = round(current_data_gb + plan.volume_gb, 2)
    added_days = plan.duration_days
    final_days = current_remaining_days + added_days
    base_timestamp = max(now_timestamp, current_expire_timestamp)
    final_expire_timestamp = base_timestamp + (added_days * 86400)

    usdt_rate = get_live_usdt_rate()
    usd_price = convert_toman_to_usd(plan.price)

    context = {
        'plan': plan,
        'current_data_gb': current_data_gb,
        'added_data_gb': plan.volume_gb,
        'final_data_gb': final_data_gb,
        'current_remaining_days': current_remaining_days,
        'added_days': added_days,
        'final_days': final_days,
        'final_expire_timestamp': final_expire_timestamp,
        'toman_price': plan.price,
        'usd_price': usd_price,
        'usdt_rate': usdt_rate,
        'is_existing_user': bool(user_info),
    }

    return render(request, 'checkout.html', context)


@login_required
def process_checkout(request):
    """Process initial order submission from the checkout page."""
    if request.method == "POST":
        plan_id = request.POST.get('plan_id')
        payment_method = request.POST.get('payment_method', 'oxapay')

        order, error = OrderService.create_order(request.user, plan_id, gateway_name=payment_method)
        if error:
            messages.error(request, error)
            return redirect('home')

        if payment_method == 'oxapay':
            invoice = create_oxapay_invoice(
                order_id=str(order.id),
                toman_amount=float(order.final_amount),
                description=order.plan_summary or f"Order #{order.id}",
            )
            if invoice and invoice.get("pay_url"):
                order.authority = invoice.get("track_id")
                order.save()
                return redirect(invoice["pay_url"])
            messages.error(request, "Unable to create OxaPay invoice. Please try again.")
            return redirect('home')
        elif payment_method == 'zarinpal':
            return redirect('initiate_payment', plan_id=plan_id)

    return redirect('home')


@login_required
def initiate_payment(request, plan_id):
    order, error = OrderService.create_order(request.user, plan_id, gateway_name='zarinpal')

    if error:
        return redirect('home')

    sample_authority = f"AUTH_{order.id.hex[:10]}"
    order.authority = sample_authority
    order.save()

    return redirect(f"/en/callback/?Authority={sample_authority}&Status=OK")


def payment_callback(request):
    authority = request.GET.get('Authority')
    payment_status = request.GET.get('Status')

    if not authority:
        return render(request, 'payment_result.html', {'success': False, 'error': 'Payment authority code not found.'})

    try:
        order = Order.objects.get(authority=authority, status=Order.StatusChoices.PENDING)
    except Order.DoesNotExist:
        return render(
            request,
            'payment_result.html',
            {'success': False, 'error': 'No valid pending order found for this payment.'},
        )

    if payment_status == 'OK':
        PaymentProcessingService.process_successful_order(order, ref_id="123456789")
        return render(request, 'payment_result.html', {'success': True, 'order': order})

    order.status = Order.StatusChoices.FAILED
    order.save()
    return render(
        request,
        'payment_result.html',
        {'success': False, 'error': 'Payment was canceled or failed.'},
    )


@login_required
def validate_referral_code(request):
    if request.method == "POST":
        code = request.POST.get('code', '').strip()
        if not code:
            return JsonResponse({'valid': False, 'message': 'Referral code is required.'})

        try:
            marketer = MarketerProfile.objects.get(code=code, is_active=True)
            return JsonResponse({
                'valid': True,
                'discount_rate': float(marketer.discount_rate),
                'message': f'Valid referral code ({int(marketer.discount_rate)}% discount).',
            })
        except MarketerProfile.DoesNotExist:
            return JsonResponse({'valid': False, 'message': 'Referral code not found.'})

    return JsonResponse({'valid': False, 'message': 'Invalid request method.'})