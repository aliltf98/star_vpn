# market/services.py
import time
from datetime import timezone as dt_timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from main.models import MainPlansLayout
from services.PanelManager import PanelManager
from .models import Order, Commission, PlanTier, UserSubscription
from .pricing import calculate_custom_plan_price


class OrderService:

    @staticmethod
    def create_custom_order(
        user,
        tier_slug: str,
        volume_gb: int,
        duration_days: int,
        max_devices: int,
        gateway_name: str = Order.GatewayChoices.OXAPAY,
    ):
        """
        Validate custom plan parameters, calculate exact price with user discount,
        and create a pending Order.
        """
        try:
            tier = PlanTier.objects.get(slug=tier_slug, is_active=True)
        except PlanTier.DoesNotExist:
            return None, "Selected plan tier is not available."

        try:
            pricing = calculate_custom_plan_price(
                tier=tier,
                volume_gb=int(volume_gb),
                duration_days=int(duration_days),
                max_devices=int(max_devices),
                user=user,
            )
        except ValidationError as e:
            error_msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            return None, error_msg
        except (ValueError, TypeError):
            return None, "Invalid numeric values provided for plan configuration."

        is_first_order = not Order.objects.filter(
            user=user, status=Order.StatusChoices.COMPLETED
        ).exists()

        order = Order.objects.create(
            user=user,
            tier=tier,
            volume_gb=pricing["volume_gb"],
            duration_days=pricing["duration_days"],
            max_devices=pricing["max_devices"],
            plan_summary=pricing["summary"],
            plan_price=pricing["original_price"],
            discount_amount=pricing["discount_amount"],
            final_amount=pricing["final_price"],
            is_first_order=is_first_order,
            gateway_name=gateway_name,
            status=Order.StatusChoices.PENDING,
        )

        return order, None

    @staticmethod
    def create_order(user, plan_id, gateway_name=Order.GatewayChoices.MARKET):
        """Legacy fixed plan order creation (kept for backward compatibility)."""
        try:
            plan = MainPlansLayout.objects.get(id=plan_id)
        except MainPlansLayout.DoesNotExist:
            return None, "Selected plan is invalid."

        plan_price = plan.price
        discount_amount = 0

        user_profile = getattr(user, 'profile', None)
        marketer = user_profile.referred_by if user_profile else None

        if marketer and marketer.is_active and marketer.user != user:
            discount_amount = (plan_price * marketer.discount_rate) / 100

        final_amount = max(0, plan_price - discount_amount)
        is_first_order = not Order.objects.filter(
            user=user, status=Order.StatusChoices.COMPLETED
        ).exists()

        order = Order.objects.create(
            user=user,
            plan=plan,
            volume_gb=plan.volume_gb,
            duration_days=plan.duration_days,
            max_devices=plan.user_limit,
            plan_summary=f"Plan: {plan.title} • {plan.volume_gb} GB • {plan.duration_days} Days",
            plan_price=plan_price,
            discount_amount=discount_amount,
            final_amount=final_amount,
            is_first_order=is_first_order,
            gateway_name=gateway_name,
            status=Order.StatusChoices.PENDING,
        )

        return order, None


class PaymentProcessingService:

    @staticmethod
    @transaction.atomic
    def process_successful_order(order: Order, ref_id: str = None):
        """
        Process a completed order:
        1. Mark order as COMPLETED.
        2. Sync volume & expiration with Marzban panel (supports unlimited = 0).
        3. Create or update local UserSubscription record.
        4. Calculate and credit marketer commission.
        """
        if order.status == Order.StatusChoices.COMPLETED:
            return True, "This order has already been processed."

        # 1. Update order status
        order.status = Order.StatusChoices.COMPLETED
        if ref_id:
            order.ref_id = ref_id
        order.save()

        user = order.user
        username = user.username

        # Resolve volume, duration, and device limit (supports both custom & legacy orders)
        added_volume_gb = order.volume_gb if order.tier else (order.plan.volume_gb if order.plan else 0)
        added_days = order.duration_days if order.tier else (order.plan.duration_days if order.plan else 30)
        max_devices = order.max_devices if order.tier else (order.plan.user_limit if order.plan else 1)

        is_unlimited_vol = (added_volume_gb == 0)
        is_unlimited_dur = (added_days == 0)

        # 2. Sync and activate in Marzban panel
        now_timestamp = int(time.time())
        user_info = PanelManager.get_user_info(username)

        if user_info and isinstance(user_info, dict) and 'username' in user_info:
            # Existing user in Marzban
            if is_unlimited_vol:
                new_total_data_gb = 0  # 0 means unlimited in Marzban
            else:
                used_bytes = user_info.get('used_traffic', 0) or 0
                limit_bytes = user_info.get('data_limit', 0) or 0
                remaining_bytes = max(0, limit_bytes - used_bytes)
                current_data_gb = remaining_bytes / (1024 ** 3)
                new_total_data_gb = current_data_gb + added_volume_gb

            if is_unlimited_dur:
                new_expire = 0  # 0 means never expire in Marzban
                expire_dt = None
            else:
                current_expire = user_info.get('expire') or 0
                base_expire = max(now_timestamp, current_expire)
                new_expire = base_expire + (added_days * 86400)
                expire_dt = timezone.datetime.fromtimestamp(new_expire, tz=dt_timezone.utc)

            PanelManager.modify_user(
                username,
                data_limit_gb=new_total_data_gb,
                expire_timestamp=new_expire,
            )
        else:
            # New user in Marzban
            new_total_data_gb = 0 if is_unlimited_vol else added_volume_gb
            if is_unlimited_dur:
                new_expire = 0
                expire_dt = None
            else:
                new_expire = now_timestamp + (added_days * 86400)
                expire_dt = timezone.datetime.fromtimestamp(new_expire, tz=dt_timezone.utc)

            PanelManager.create_user(
                username,
                data_limit_gb=new_total_data_gb,
                expire_timestamp=new_expire,
            )

        # 3. Create or update local UserSubscription
        subscription, created = UserSubscription.objects.get_or_create(
            user=user,
            defaults={
                'plan': order.plan,
                'tier': order.tier,
                'order': order,
                'expire_date': expire_dt,
                'total_volume_gb': added_volume_gb,
                'max_devices': max_devices,
                'is_active': True,
            },
        )

        if not created:
            subscription.plan = order.plan
            subscription.tier = order.tier
            subscription.order = order
            subscription.expire_date = expire_dt
            subscription.max_devices = max_devices
            if is_unlimited_vol:
                subscription.total_volume_gb = 0
            else:
                subscription.total_volume_gb += added_volume_gb
            subscription.is_active = True
            subscription.save()

        # 4. Calculate and credit marketer commission
        PaymentProcessingService._apply_commission(order)

        return True, "Subscription activated successfully in panel and system."

    @staticmethod
    def _apply_commission(order: Order):
        """Calculate first-order or renewal commission and credit marketer wallet."""
        try:
            user_profile = getattr(order.user, 'profile', None)
        except Exception:
            return

        if not user_profile:
            return

        marketer = user_profile.referred_by
        if not marketer or not marketer.is_active or marketer.user == order.user:
            return

        if order.is_first_order:
            commission_type = Commission.CommissionTypes.FIRST_ORDER
            rate = marketer.first_order_commission_rate
        else:
            commission_type = Commission.CommissionTypes.RENEWAL
            rate = marketer.renewal_commission_rate

        commission_amount = (order.final_amount * rate) / 100

        Commission.objects.get_or_create(
            order=order,
            defaults={
                'marketer': marketer,
                'commission_type': commission_type,
                'order_amount': order.final_amount,
                'commission_amount': commission_amount,
                'applied_rate': rate,
                'status': Commission.StatusChoices.APPROVED,
            },
        )

        marketer.wallet_balance += commission_amount
        marketer.save()