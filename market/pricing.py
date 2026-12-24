# market/pricing.py
from decimal import Decimal
from django.core.exceptions import ValidationError
from .models import PlanTier, PlanBuilderSettings


def get_user_discount_info(user):
    """
    Determine applicable discount rate for a logged-in user:
    - Regular user referred by an active marketer -> marketer.discount_rate
    - Seller (has active marketer_profile) -> marketer_profile.discount_rate
    """
    if not user or not user.is_authenticated:
        return {"rate": Decimal("0"), "source": None, "label": ""}

    # 1. Check if user is a seller with an active marketer profile
    marketer_profile = getattr(user, 'marketer_profile', None)
    if marketer_profile and marketer_profile.is_active and marketer_profile.discount_rate > 0:
        return {
            "rate": marketer_profile.discount_rate,
            "source": "seller",
            "label": f"Seller Discount ({int(marketer_profile.discount_rate)}%)",
        }

    # 2. Check if user was referred by an active marketer
    user_profile = getattr(user, 'profile', None)
    if user_profile and user_profile.referred_by and user_profile.referred_by.is_active:
        rate = user_profile.referred_by.discount_rate
        if rate > 0:
            return {
                "rate": rate,
                "source": "referral",
                "label": f"Referral Discount ({int(rate)}%)",
            }

    return {"rate": Decimal("0"), "source": None, "label": ""}


def calculate_custom_plan_price(tier: PlanTier, volume_gb: int, duration_days: int, max_devices: int, user=None):
    """
    Validate custom plan parameters and compute exact pricing with user discount.
    volume_gb == 0 means Unlimited Volume.
    duration_days == 0 means Unlimited Duration.
    """
    if not tier.is_active:
        raise ValidationError("Selected plan tier is currently inactive.")

    limits = PlanBuilderSettings.get_solo()

    # Validate devices
    if not (limits.min_devices <= max_devices <= limits.max_devices):
        raise ValidationError(f"Devices must be between {limits.min_devices} and {limits.max_devices}.")

    # Validate volume
    is_unlimited_vol = (volume_gb == 0)
    if is_unlimited_vol:
        if not tier.allow_unlimited_volume:
            raise ValidationError(f"Unlimited volume is not available for the {tier.name} tier.")
    else:
        if not (limits.min_volume_gb <= volume_gb <= limits.max_volume_gb):
            raise ValidationError(f"Volume must be between {limits.min_volume_gb} and {limits.max_volume_gb} GB.")

    # Validate duration & enforce Unlimited Volume max days rule (default 30 days)
    is_unlimited_dur = (duration_days == 0)
    if is_unlimited_vol:
        if is_unlimited_dur or duration_days > tier.unlimited_volume_max_days:
            raise ValidationError(
                f"Duration for unlimited volume plans cannot exceed {tier.unlimited_volume_max_days} days."
            )
        if duration_days < limits.min_duration_days:
            raise ValidationError(f"Minimum duration is {limits.min_duration_days} days.")
    else:
        if is_unlimited_dur:
            if not tier.allow_unlimited_duration:
                raise ValidationError(f"Unlimited duration is not available for the {tier.name} tier.")
        elif not (limits.min_duration_days <= duration_days <= limits.max_duration_days):
            raise ValidationError(
                f"Duration must be between {limits.min_duration_days} and {limits.max_duration_days} days."
            )

    # Calculate original price
    vol_cost = tier.unlimited_volume_price if is_unlimited_vol else (Decimal(volume_gb) * tier.price_per_gb)
    dur_cost = tier.unlimited_duration_price if is_unlimited_dur else (Decimal(duration_days) * tier.price_per_day)
    extra_devices = max(0, max_devices - 1)
    device_cost = Decimal(extra_devices) * tier.price_per_extra_device

    original_price = tier.base_price + vol_cost + dur_cost + device_cost

    # Apply user discount
    discount_info = get_user_discount_info(user)
    discount_rate = discount_info["rate"]
    discount_amount = (original_price * discount_rate) / Decimal("100")
    final_price = max(Decimal("0"), original_price - discount_amount)

    # Build human-readable summary
    vol_label = "Unlimited" if is_unlimited_vol else f"{volume_gb} GB"
    dur_label = "Unlimited" if is_unlimited_dur else f"{duration_days} Days"
    dev_label = f"{max_devices} Device" if max_devices == 1 else f"{max_devices} Devices"
    summary = f"Plan: {tier.name} • Volume: {vol_label} • Duration: {dur_label} • {dev_label}"

    return {
        "tier": tier.slug,
        "tier_name": tier.name,
        "volume_gb": volume_gb,
        "duration_days": duration_days,
        "max_devices": max_devices,
        "summary": summary,
        "original_price": int(original_price),
        "discount_rate": float(discount_rate),
        "discount_label": discount_info["label"],
        "discount_amount": int(discount_amount),
        "final_price": int(final_price),
    }