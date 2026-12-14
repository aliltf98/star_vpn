from django.db.models import Q
from django.utils import timezone
from datetime import timedelta
from .models import BlockedClient

MAX_LOGIN_ATTEMPTS = 5
BLOCK_DURATION_MINUTES = 60  # اگر None بگذارید، مسدودی دائمی می‌شود و فقط ادمین می‌تواند باز کند


def get_client_ip(request):
    """استخراج IP واقعی کاربر با پشتیبانی از Cloudflare و Reverse Proxy"""
    cf_ip = request.META.get('HTTP_CF_CONNECTING_IP')
    if cf_ip:
        return cf_ip.strip()
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        return x_forwarded_for.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def is_client_blocked(ip_address=None, device_id=None):
    """بررسی اینکه آیا IP یا Device ID در لیست سیاه قرار دارد یا خیر"""
    query = Q()
    if ip_address:
        query |= Q(ip_address=ip_address)
    if device_id:
        query |= Q(device_id=device_id)

    if not query:
        return False

    records = BlockedClient.objects.filter(query, is_blocked=True)
    for record in records:
        if record.check_is_currently_blocked():
            return True
    return False


def register_failed_login(ip_address=None, device_id=None):
    """ثبت یک تلاش ناموفق و مسدودسازی در صورت رسیدن به سقف مجاز (۵ بار)"""
    if not ip_address and not device_id:
        return False

    # جستجو بر اساس IP یا Device ID موجود
    query = Q()
    if ip_address:
        query |= Q(ip_address=ip_address)
    if device_id:
        query |= Q(device_id=device_id)

    record = BlockedClient.objects.filter(query).first()
    if not record:
        record = BlockedClient(ip_address=ip_address, device_id=device_id)
    else:
        # تکمیل اطلاعات در صورتی که قبلاً فقط IP یا فقط Device ثبت شده بوده
        if ip_address and not record.ip_address:
            record.ip_address = ip_address
        if device_id and not record.device_id:
            record.device_id = device_id

    record.failed_attempts += 1

    if record.failed_attempts >= MAX_LOGIN_ATTEMPTS:
        record.is_blocked = True
        if BLOCK_DURATION_MINUTES:
            record.blocked_until = timezone.now() + timedelta(minutes=BLOCK_DURATION_MINUTES)
        else:
            record.blocked_until = None  # مسدودی دائمی تا زمان رفع توسط ادمین

    record.save()
    return record.is_blocked


def reset_failed_attempts(ip_address=None, device_id=None):
    """پاک کردن شمارنده خطا پس از یک ورود موفق"""
    query = Q()
    if ip_address:
        query |= Q(ip_address=ip_address)
    if device_id:
        query |= Q(device_id=device_id)

    if query:
        BlockedClient.objects.filter(query).update(
            failed_attempts=0,
            is_blocked=False,
            blocked_until=None
        )