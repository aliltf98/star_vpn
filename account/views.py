# account/views.py
import os
import sys
import uuid
import datetime
import time

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Sum, Q
from django.db.models.functions import TruncMonth
from django.contrib.auth.models import User
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.shortcuts import render, redirect
from django.utils import timezone

from account.models import UserProfile
from account.security import (
    get_client_ip,
    is_client_blocked,
    register_failed_login,
    reset_failed_attempts,
)
from market.models import *
from services.PanelManager import PanelManager
from services.models import ServiceProfile
from market.pricing import calculate_custom_plan_price, get_user_discount_info
from market.services import PaymentProcessingService


def register(request):
    # Retrieve the 'next' parameter from URL (GET) or form data (POST)
    next_url = request.POST.get('next') or request.GET.get('next')

    if request.method == 'POST':
        regtype = request.POST.get('reg')
        username = request.POST.get('username', '').strip()
        pass1 = request.POST.get('pass1')
        client_ip = get_client_ip(request)

        # Determine the final destination after successful login or registration
        redirect_target = next_url if next_url else '/'

        if regtype == "signin":
            # Check if the user's IP is blocked before proceeding
            if is_client_blocked(ip_address=client_ip):
                messages.error(request, 'Your access has been blocked due to multiple failed login attempts.')
                return redirect(f"{request.path}?next={next_url}" if next_url else 'register')

            user = None
            usr = None

            if UserProfile.objects.filter(profile__username=username).exists():
                usr = UserProfile.objects.select_related('profile').get(profile__username=username)

            elif username.isdigit() and UserProfile.objects.filter(phone_number=username).exists():
                usr = UserProfile.objects.select_related('profile').get(phone_number=username)

            if usr:
                user = authenticate(request, username=usr.profile.username, password=pass1)

            if user is None:
                just_blocked = register_failed_login(ip_address=client_ip)
                if just_blocked:
                    messages.error(request, 'Your IP has been blocked after 5 failed password attempts.')
                else:
                    messages.error(request, 'Invalid username or password.')
                return redirect(f"{request.path}?next={next_url}" if next_url else 'register')
            else:
                reset_failed_attempts(ip_address=client_ip)
                login(request, user)
                messages.success(request, "Logged in successfully.")
                return redirect(redirect_target)

        elif regtype == "signup":
            pass2 = request.POST.get('pass2')
            phone_number = request.POST.get('number', '').strip()

            if User.objects.filter(username=username).exists():
                messages.error(request, "This username is already taken.")
                return redirect(f"{request.path}?next={next_url}" if next_url else 'register')

            if phone_number.isdigit() and UserProfile.objects.filter(phone_number=phone_number).exists():
                messages.error(request, "This phone number is already registered.")
                return redirect(f"{request.path}?next={next_url}" if next_url else 'register')

            if pass1 != pass2:
                messages.error(request, "Passwords do not match.")
                return redirect(f"{request.path}?next={next_url}" if next_url else 'register')

            user = User.objects.create_user(username=username, password=pass1)
            UserProfile.objects.create(
                profile=user,
                phone_number=int(phone_number) if phone_number.isdigit() else None,
            )

            # Automatically log in the user after registration
            login(request, user)
            messages.success(request, 'Your account has been created successfully.')
            return redirect(redirect_target)

        else:
            return redirect('register')

    return render(request, "registration.html", {'next': next_url})


def signout(request):
    try:
        logout(request)
        messages.error(request, "You have been logged out successfully.")
    except Exception as e:
        messages.error(request, str(e))
        print(e)
    return redirect("/")


def humanbytes(B):
    B = float(B)
    KB = float(1024)
    MB = float(KB ** 2)
    GB = float(KB ** 3)
    TB = float(KB ** 4)

    if B < KB:
        return '{0} {1}'.format(B, 'Bytes' if 0 == B > 1 else 'Byte')
    elif KB <= B < MB:
        return '{0:.2f} KB'.format(B / KB)
    elif MB <= B < GB:
        return '{0:.2f} MB'.format(B / MB)
    elif GB <= B < TB:
        return '{0:.2f} GB'.format(B / GB)
    elif TB <= B:
        return '{0:.2f} TB'.format(B / TB)


def subscription(request):
    username = request.user.username
    # 1. Check if the user is authenticated
    if not request.user.is_authenticated:
        return render(request, "subscription.html", {
            "require_login": True
        })

    # 2. Check if the user exists in the Django database
    try:
        target_user = User.objects.get(username=username)
    except User.DoesNotExist:
        return render(request, "subscription.html", {
            "user_not_found": True
        })

    # 3. Check access permissions (only the user or a superuser can view)
    if request.user != target_user and not request.user.is_superuser:
        return render(request, "subscription.html", {
            "permission_denied": True
        })

    # 4. Fetch information from the panel
    panel_info = PanelManager.get_user_info(username)

    if not panel_info:
        return render(request, "subscription.html", {
            "user_not_found": True
        })

    devices_data = []
    try:
        service_prof = ServiceProfile.objects.filter(profile__profile__username=username).first()

        if service_prof:
            for conn in service_prof.connections.all():
                devices_data.append({
                    "device_id": conn.device_id,
                    "model_name": conn.model_name,
                    "is_blocked": conn.is_blocked,
                    "traffic_used": humanbytes(conn.traffic_used)
                })
    except Exception as e:
        exc_type, exc_obj, exc_tb = sys.exc_info()
        fname = os.path.split(exc_tb.tb_frame.f_code.co_filename)[1]
        print(exc_type, fname, exc_tb.tb_lineno)
        print("Error fetching devices:", e)

    context = {
        "target_user": target_user.username,
        "expire": panel_info.get('expire'),
        "data_limit": humanbytes(panel_info.get('data_limit', 0)),
        "note": panel_info.get('note'),
        "status": panel_info.get('status'),
        "used_traffic": humanbytes(panel_info.get('lifetime_used_traffic', 0)),
        "devices": devices_data,
    }

    return render(request, "subscription.html", context)


@login_required
def dashboard_view(request):
    user = request.user
    context = {}

    # Get user profile to check role
    user_profile = getattr(user, 'profile', None)
    user_type = user_profile.type if user_profile else UserProfile.UserType.REGULAR

    # Add all plans to context for the "Add User" modal
    context['available_plans'] = MainPlansLayout.objects.all()

    # ==================== 1. Super Admin Dashboard ==================== #
    if user_type == UserProfile.UserType.ADMIN or user.is_superuser:
        context['user_role'] = 'admin'

        # Admins also have their own marketer/financial profile
        marketer_profile = getattr(user, 'marketer_profile', None)
        context['marketer_profile'] = marketer_profile

        # List of all sellers along with their referred user counts
        marketers_list = MarketerProfile.objects.annotate(
            referred_count=Count('referred_users')
        ).select_related('user')
        context['marketers_list'] = marketers_list

        # Top 10 most recently registered users across the entire platform
        all_profiles = UserProfile.objects.select_related('profile', 'referred_by__user').order_by('-profile__date_joined')[:10]
        all_system_users = []
        for item in all_profiles:
            active_sub = item.profile.subscriptions.filter(is_active=True).first() if hasattr(item.profile, 'subscriptions') else None
            plan_title = active_sub.plan.title if (active_sub and hasattr(active_sub, 'plan')) else 'No active plan'

            all_system_users.append({
                'user': item.profile,
                'referred_by': item.referred_by,
                'active_plan': plan_title,
                'user_type': item.type
            })
        context['all_system_users'] = all_system_users

        # Pie chart statistics (total regular users and marketers)
        context['total_regular_users'] = UserProfile.objects.filter(type=UserProfile.UserType.REGULAR).count()
        context['total_marketers_count'] = MarketerProfile.objects.count()

        # Calculate overall system sales line chart data
        sales_chart_data = (
            Order.objects.filter(status=Order.StatusChoices.COMPLETED)
            .annotate(month=TruncMonth('created_at'))
            .values('month')
            .annotate(total_sales=Count('id'), total_revenue=Sum('final_amount'))
            .order_by('month')
        )
        context['sales_chart_data'] = list(sales_chart_data)

    # ==================== 2. Seller Dashboard ==================== #
    elif user_type == UserProfile.UserType.SELLER and hasattr(user, 'marketer_profile'):
        marketer = user.marketer_profile
        context['user_role'] = 'seller'
        context['marketer_profile'] = marketer

        # Top 10 most recently registered users referred by this seller
        referred_users = marketer.referred_users.select_related('profile').annotate(
            calculated_renewal_count=Count(
                'profile__orders',
                filter=Q(profile__orders__status=Order.StatusChoices.COMPLETED)
            )
        ).order_by('-profile__date_joined')[:10]

        enriched_referred_users = []
        for ref in referred_users:
            active_sub = getattr(ref.profile, 'subscriptions', None)
            active_plan = active_sub.filter(is_active=True).first() if active_sub else None

            enriched_referred_users.append({
                'profile': ref.profile,
                'renewal_count': ref.calculated_renewal_count,
                'active_plan': active_plan.plan.title if (active_plan and hasattr(active_plan, 'plan')) else 'No active plan'
            })

        context['referred_users'] = enriched_referred_users
        referred_user_users = [ref['profile'] for ref in enriched_referred_users]

        # Calculate seller-specific sales line chart data
        sales_chart_data = (
            Order.objects.filter(user__in=referred_user_users, status=Order.StatusChoices.COMPLETED)
            .annotate(month=TruncMonth('created_at'))
            .values('month')
            .annotate(total_sales=Count('id'), total_revenue=Sum('final_amount'))
            .order_by('month')
        )
        context['sales_chart_data'] = list(sales_chart_data)

    # ==================== 3. Regular User Dashboard ==================== #
    else:
        context['user_role'] = 'regular'

        active_subscription = user.subscriptions.filter(is_active=True).first()

        context['user_profile'] = user_profile
        context['active_subscription'] = active_subscription

        panel_info = PanelManager.get_user_info(user.username)

        if panel_info:
            context['expire'] = panel_info.get('expire')
            context['data_limit'] = humanbytes(panel_info.get('data_limit', 0))
            context['note'] = panel_info.get('note')
            context['status'] = panel_info.get('status')
            context['used_traffic'] = humanbytes(panel_info.get('lifetime_used_traffic', 0))

        devices_data = []
        try:
            service_prof = ServiceProfile.objects.filter(profile__profile__username=user.username).first()
            if service_prof:
                for conn in service_prof.connections.all():
                    devices_data.append({
                        "device_id": conn.device_id,
                        "model_name": conn.model_name,
                        "is_blocked": conn.is_blocked,
                        "traffic_used": humanbytes(conn.traffic_used)
                    })
        except Exception as e:
            print("Error fetching devices in dashboard:", e)

        context['devices'] = devices_data

    return render(request, 'dashboard/index.html', context)


@login_required
def profile_view(request):
    user = request.user
    profile = UserProfile.objects.get(profile=user)
    marketer_profile = getattr(user, 'marketer_profile', None)

    if request.method == 'POST':
        first_name = request.POST.get('first_name')
        last_name = request.POST.get('last_name')
        email = request.POST.get('email')
        phone_number = request.POST.get('phone_number')

        user.first_name = first_name
        user.last_name = last_name
        user.email = email
        user.save()

        profile.phone_number = phone_number
        profile.save()

        if marketer_profile:
            marketer_profile.card_number = request.POST.get('card_number')
            marketer_profile.shaba_number = request.POST.get('shaba_number')
            marketer_profile.bank_name = request.POST.get('bank_name')
            marketer_profile.save()

        messages.success(request, 'Profile information updated successfully.')
        return redirect('profile')

    context = {
        'profile': profile,
        'marketer_profile': marketer_profile,
    }
    return render(request, 'dashboard/partials/profile.html', context)


@login_required
@transaction.atomic
def new_user(request):
    user_profile = getattr(request.user, 'profile', None)
    is_real_admin = request.user.is_superuser or (
        user_profile and user_profile.type == UserProfile.UserType.ADMIN
    )

    if request.method == 'GET':
        context = {
            'available_plans': MainPlansLayout.objects.all(),
            'is_admin': is_real_admin,
        }
        return render(request, 'dashboard/partials/new_user.html', context)

    if request.method == 'POST':
        input_username = request.POST.get('username', '').strip()
        password = request.POST.get('password')
        phone_number = request.POST.get('phone_number', '').strip()
        phone_number = phone_number if phone_number else None

        plan_id = request.POST.get('plan_id')
        has_dashboard_access = request.POST.get('has_dashboard_access') == 'true'

        user_type = request.POST.get('user_type', 'regular') if is_real_admin else 'regular'
        promo_code = request.POST.get('promo_code', '').strip() if is_real_admin else ''

        marketer = getattr(request.user, 'marketer_profile', None)

        # Determine final username and referring marketer
        if user_type == 'regular' and marketer:
            final_username = f"{marketer.code}_{input_username}"
            referred_by_marketer = marketer
        else:
            final_username = input_username
            referred_by_marketer = None

        # 1. Check for duplicate final username
        if User.objects.filter(username=final_username).exists():
            messages.error(request, 'This username is already registered in the system.')
            return redirect('new_user')

        # 2. Check for duplicate promo code (admins only when creating a seller/admin)
        if user_type in ['seller', 'admin'] and promo_code and is_real_admin:
            if MarketerProfile.objects.filter(code=promo_code).exists():
                messages.error(request, 'This promo code is already in use. Please choose another one.')
                return redirect('new_user')

        try:
            selected_plan = None
            plan_price = 0
            if plan_id and user_type == 'regular':
                try:
                    selected_plan = MainPlansLayout.objects.get(id=plan_id)
                    plan_price = selected_plan.price
                except MainPlansLayout.DoesNotExist:
                    pass

            plan_volume = selected_plan.volume_gb if selected_plan else 10
            plan_duration_days = selected_plan.duration_days if (
                selected_plan and hasattr(selected_plan, 'duration_days')
            ) else 30

            expire_timestamp = int(time.time()) + (plan_duration_days * 86400)

            # Check wallet credit limit (for sellers or admins with marketer profiles)
            if marketer and selected_plan:
                projected_balance = marketer.wallet_balance - plan_price
                if projected_balance < -1000000:
                    messages.error(request, 'Your wallet debt limit has been reached.')
                    return redirect('new_user')

            # 3. Create user in the Marzban panel
            marzban_response = PanelManager.create_user(
                username=final_username,
                data_limit_gb=plan_volume,
                expire_timestamp=expire_timestamp
            )

            if not marzban_response:
                messages.error(request, 'Error communicating with the panel; user was not created.')
                return redirect('new_user')

            # 4. Create user in the local Django database
            user = User.objects.create_user(
                username=final_username,
                password=password
            )

            # Set user permissions
            if user_type == 'admin':
                user.is_superuser = True
                user.is_staff = True
            else:
                user.is_staff = has_dashboard_access
            user.save()

            # 5. Create associated profiles based on user type
            if user_type in ['admin', 'seller'] and is_real_admin:
                final_code = promo_code if promo_code else f"CODE_{input_username}"
                MarketerProfile.objects.create(
                    user=user,
                    code=final_code,
                    wallet_balance=0
                )

            UserProfile.objects.create(
                profile=user,
                phone_number=phone_number,
                type=user_type,
                referred_by=referred_by_marketer
            )

            # 6. Create order and subscription for regular users with a selected plan
            if selected_plan and user_type == 'regular':
                expire_dt = datetime.datetime.fromtimestamp(expire_timestamp, tz=datetime.timezone.utc)
                subscription_url = marzban_response.get('subscription_url')

                order = Order.objects.create(
                    user=user,
                    plan=selected_plan,
                    plan_price=plan_price,
                    discount_amount=0,
                    final_amount=plan_price,
                    is_first_order=True,
                    status=Order.StatusChoices.COMPLETED,
                    gateway_name='market'
                )

                if marketer:
                    marketer.wallet_balance -= plan_price
                    marketer.save()

                UserSubscription.objects.create(
                    user=user,
                    plan=selected_plan,
                    order=order,
                    expire_date=expire_dt,
                    total_volume_gb=plan_volume,
                    is_active=True,
                    subscription_url=subscription_url
                )

            messages.success(request, 'New user and associated settings created successfully.')
            return redirect('dashboard')

        except Exception as e:
            print("Error in new_user view:", e)
            messages.error(request, f'Error creating user: {e}')

    return redirect('dashboard')


@login_required
@transaction.atomic
def dashboard_wallet(request):
    user = request.user
    marketer_profile = MarketerProfile.objects.get(user=user)

    if request.method == 'POST':
        try:
            amount = int(request.POST.get('amount', 0))
            gateway_name = request.POST.get('gateway_name', Order.GatewayChoices.ZARINPAL)

            if amount > 0:
                marketer_profile.wallet_balance += amount
                marketer_profile.save()

                Order.objects.create(
                    user=user,
                    plan_price=amount,
                    final_amount=amount,
                    status=Order.StatusChoices.COMPLETED,
                    gateway_name=gateway_name,
                    ref_id=f"WLT-{uuid.uuid4().hex[:8].upper()}"
                )
                messages.success(request, f'Your wallet has been topped up with {amount:,} Tomans.')
            else:
                messages.error(request, 'The entered amount must be greater than zero.')
        except ValueError:
            messages.error(request, 'Please enter a valid number.')

        return redirect('dashboard_wallet')

    transactions = Order.objects.filter(user=user).order_by('-created_at')

    context = {
        'marketer_profile': marketer_profile,
        'transactions': transactions,
        'gateway_choices': Order.GatewayChoices.choices,
    }
    return render(request, 'dashboard/partials/dashboard_wallet.html', context)


@login_required
def dashboard_subscription(request):
    user = request.user
    panel_info = PanelManager.get_user_info(user.username)

    context = {
        'target_user': user.username,
        'status': panel_info.get('status', 'active') if panel_info else 'active',
        'data_limit': humanbytes(panel_info.get('data_limit', 0)) if panel_info else 'Unlimited',
        'used_traffic': humanbytes(panel_info.get('lifetime_used_traffic', 0)) if panel_info else '0',
        'expire': panel_info.get('expire'),
        'note': panel_info.get('note', ''),
    }

    devices_data = []
    try:
        service_prof = ServiceProfile.objects.filter(profile__profile__username=user.username).first()
        if service_prof:
            for conn in service_prof.connections.all():
                devices_data.append({
                    "device_id": conn.device_id,
                    "model_name": conn.model_name,
                    "is_blocked": conn.is_blocked,
                    "traffic_used": humanbytes(conn.traffic_used)
                })
    except Exception as e:
        print("Error fetching devices in subscription view:", e)

    context['devices'] = devices_data
    return render(request, 'dashboard/partials/dashboard_subscription.html', context)

@login_required
@transaction.atomic
def new_service_order(request):
    user = request.user
    user_profile = getattr(user, 'profile', None)
    user_type = user_profile.type if user_profile else UserProfile.UserType.REGULAR
    is_admin = user.is_superuser or user_type == UserProfile.UserType.ADMIN
    is_seller = (user_type == UserProfile.UserType.SELLER) and hasattr(user, 'marketer_profile')
    marketer = getattr(user, 'marketer_profile', None)

    # 1. تعیین لیست کاربران قابل انتخاب برای ادمین و فروشنده
    selectable_users = []
    if is_admin:
        selectable_users = User.objects.all().order_by('-date_joined')
    elif is_seller:
        referred_ids = marketer.referred_users.values_list('profile_id', flat=True)
        selectable_users = User.objects.filter(Q(id=user.id) | Q(id__in=referred_ids)).order_by('-date_joined')

    # تعیین کاربر هدف (اگر از دکمه تمدید در جداول آمده باشد)
    target_user_id = request.POST.get('target_user_id') or request.GET.get('user_id')
    target_user = user
    if target_user_id and (is_admin or is_seller):
        candidate = User.objects.filter(id=target_user_id).first()
        if candidate:
            if is_admin or candidate == user or marketer.referred_users.filter(profile=candidate).exists():
                target_user = candidate

    # 2. پردازش ثبت سفارش (POST)
    if request.method == 'POST':
        tier_slug = request.POST.get('tier')
        volume_gb = request.POST.get('volume_gb', 0)
        duration_days = request.POST.get('duration_days', 30)
        max_devices = request.POST.get('max_devices', 1)
        payment_method = request.POST.get('payment_method', 'zarinpal')

        try:
            tier = PlanTier.objects.get(slug=tier_slug, is_active=True)
            pricing = calculate_custom_plan_price(
                tier=tier,
                volume_gb=int(volume_gb),
                duration_days=int(duration_days),
                max_devices=int(max_devices),
                user=user,  # تخفیف بر اساس خریدار (فروشنده یا کاربر دارای معرف)
            )
        except Exception as e:
            messages.error(request, f"خطا در مشخصات پلن: {e}")
            return redirect(f"{request.path}?user_id={target_user.id}")

        final_amount = pricing['final_price']
        is_first_order = not Order.objects.filter(
            user=target_user, status=Order.StatusChoices.COMPLETED
        ).exists()

        # حالت الف: ثبت رایگان / هدیه مدیریت (فقط ادمین)
        if payment_method == 'admin_free' and is_admin:
            order = Order.objects.create(
                user=target_user,
                tier=tier,
                volume_gb=pricing['volume_gb'],
                duration_days=pricing['duration_days'],
                max_devices=pricing['max_devices'],
                plan_summary=pricing['summary'],
                plan_price=pricing['original_price'],
                discount_amount=pricing['original_price'],
                final_amount=0,
                is_first_order=is_first_order,
                status=Order.StatusChoices.PENDING,
                gateway_name=Order.GatewayChoices.MARKET,
                admin_note=f"Activated for free by admin ({user.username})",
            )
            PaymentProcessingService.process_successful_order(order, ref_id=f"FREE-{uuid.uuid4().hex[:8].upper()}")
            messages.success(request, f"پلن جدید برای کاربر {target_user.username} به‌صورت رایگان فعال شد.")
            return redirect('dashboard')

        # حالت ب: پرداخت آنی از کیف پول (ادمین یا فروشنده با سقف بدهی -1,000,000 تومان)
        if payment_method == 'wallet' and marketer:
            projected_balance = marketer.wallet_balance - final_amount
            if projected_balance < -1000000:
                messages.error(
                    request,
                    f"موجودی کافی نیست. سقف بدهی مجاز کیف پول -1,000,000 تومان است (موجودی فعلی: {marketer.wallet_balance:,} تومان)."
                )
                return redirect(f"{request.path}?user_id={target_user.id}")

            order = Order.objects.create(
                user=target_user,
                tier=tier,
                volume_gb=pricing['volume_gb'],
                duration_days=pricing['duration_days'],
                max_devices=pricing['max_devices'],
                plan_summary=pricing['summary'],
                plan_price=pricing['original_price'],
                discount_amount=pricing['discount_amount'],
                final_amount=final_amount,
                is_first_order=is_first_order,
                status=Order.StatusChoices.PENDING,
                gateway_name=Order.GatewayChoices.MARKET,
            )
            marketer.wallet_balance -= final_amount
            marketer.save()

            PaymentProcessingService.process_successful_order(order, ref_id=f"WLT-{uuid.uuid4().hex[:8].upper()}")
            messages.success(
                request,
                f"سفارش برای {target_user.username} با موفقیت فعال شد و مبلغ {final_amount:,} تومان از کیف پول کسر گردید."
            )
            return redirect('dashboard')

        # حالت ج: پرداخت آنلاین با زرین‌پال
        order = Order.objects.create(
            user=target_user,
            tier=tier,
            volume_gb=pricing['volume_gb'],
            duration_days=pricing['duration_days'],
            max_devices=pricing['max_devices'],
            plan_summary=pricing['summary'],
            plan_price=pricing['original_price'],
            discount_amount=pricing['discount_amount'],
            final_amount=final_amount,
            is_first_order=is_first_order,
            status=Order.StatusChoices.PENDING,
            gateway_name=Order.GatewayChoices.ZARINPAL,
        )
        sample_authority = f"AUTH_{order.id.hex[:10]}"
        order.authority = sample_authority
        order.save()
        return redirect(f"/fa/callback/?Authority={sample_authority}&Status=OK")

    # 3. دریافت وضعیت فعلی کاربر هدف از مرزبان برای پیش‌نمایش تمدید
    current_data_gb = 0
    current_remaining_days = 0
    now_ts = int(time.time())
    panel_info = PanelManager.get_user_info(target_user.username)
    if panel_info and isinstance(panel_info, dict):
        used_bytes = panel_info.get('used_traffic', 0) or 0
        limit_bytes = panel_info.get('data_limit', 0) or 0
        remaining_bytes = max(0, limit_bytes - used_bytes)
        current_data_gb = round(remaining_bytes / (1024 ** 3), 2)

        expire_ts = panel_info.get('expire') or 0
        if expire_ts > now_ts:
            current_remaining_days = int((expire_ts - now_ts + 86399) // 86400)

    context = {
        'is_admin': is_admin,
        'is_seller': is_seller,
        'marketer': marketer,
        'selectable_users': selectable_users,
        'target_user': target_user,
        'current_data_gb': current_data_gb,
        'current_remaining_days': current_remaining_days,
    }
    return render(request, 'dashboard/partials/new_service_order.html', context)

@login_required
@transaction.atomic
def select_plan_order(request, plan_id):
    try:
        plan = MainPlansLayout.objects.get(id=plan_id)
        is_first = not Order.objects.filter(user=request.user, status=Order.StatusChoices.COMPLETED).exists()

        Order.objects.create(
            user=request.user,
            plan=plan,
            plan_price=plan.price,
            discount_amount=0,
            final_amount=plan.price,
            is_first_order=is_first,
            status=Order.StatusChoices.PENDING,
            gateway_name=Order.GatewayChoices.MARKET
        )

        messages.success(
            request,
            f'Order for plan "{plan.title}" has been placed. You can now proceed with payment or settlement.'
        )
        return redirect('dashboard_wallet')

    except MainPlansLayout.DoesNotExist:
        messages.error(request, 'The selected plan was not found.')
        return redirect('new_service_order')