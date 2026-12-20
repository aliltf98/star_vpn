import os
import sys
import urllib.parse
import re
import time
import datetime
import traceback

from django.contrib.auth import authenticate, update_session_auth_hash
from django.db import transaction
from rest_framework import status
from rest_framework.authentication import TokenAuthentication, SessionAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from packaging import version as pkg_version

from account.models import UserProfile
from account.security import (
    get_client_ip,
    is_client_blocked,
    register_failed_login,
    reset_failed_attempts,
)
from main.models import MainPlansLayout
from market.models import Order, UserSubscription, MarketerProfile
from .PanelManager import PanelManager
from .models import *
from .serializers import *


class CheckStatusView(APIView):
    def get(self, request, username=None, osx=None, osv=None):
        # Support retrieving parameters from both URL path and Query Params
        username = username or request.query_params.get('username')
        osx = (osx or request.query_params.get('osx', '')).strip().lower()
        osv = (osv or request.query_params.get('osv', '0.0.0')).strip()
        device_id = request.query_params.get('device_id', '').strip()
        client_ip = get_client_ip(request)

        # 0. Check if IP or device is blocked due to multiple failed login attempts
        if is_client_blocked(ip_address=client_ip, device_id=device_id):
            return Response({
                "status": "action_required",
                "type": "blocked",
                "title": "System Access Blocked",
                "description": "Your IP address or device has been blocked due to multiple failed login attempts.",
                "link": "https://baham.cloud/en/dashboard"
            }, status=status.HTTP_200_OK)

        if not username:
            return Response({"error": "Username is required."}, status=status.HTTP_400_BAD_REQUEST)

        # 1. Check if the user's device is blocked by the account owner
        if device_id:
            is_device_blocked = Connection.objects.filter(
                service_profile__profile__profile__username=username,
                device_id=device_id,
                is_blocked=True
            ).exists()

            if is_device_blocked:
                return Response({
                    "status": "action_required",
                    "type": "blocked",
                    "title": "Device Access Restricted",
                    "description": "This device has been blocked by the account administrator. Please manage your active sessions or contact support.",
                    "link": "https://baham.cloud/en/dashboard"
                }, status=status.HTTP_200_OK)

        # 2. Check subscription volume and expiration status in the panel
        panel_info = PanelManager.get_user_info(username)
        if not panel_info:
            return Response({
                "status": "action_required",
                "type": "expired",
                "title": "Account Not Found",
                "description": "No active service profile was found for your account. Please activate a subscription plan to continue.",
                "link": "https://baham.cloud/en/dashboard"
            }, status=status.HTTP_200_OK)

        account_status = panel_info.get('status', 'active')
        data_limit = panel_info.get('data_limit', 0) or 0
        used_traffic = panel_info.get('used_traffic', 0) or 0
        expire_timestamp = panel_info.get('expire') or 0
        now_timestamp = int(time.time())

        is_volume_depleted = (data_limit > 0 and used_traffic >= data_limit)
        is_time_expired = (expire_timestamp > 0 and now_timestamp >= expire_timestamp)
        is_inactive = (account_status in ['expired', 'limited', 'disabled'])

        if is_volume_depleted or is_time_expired or is_inactive:
            return Response({
                "status": "action_required",
                "type": "expired",
                "title": "Subscription Expired or Depleted",
                "description": "Your data allowance has been used up or your subscription period has ended. Please renew your plan to restore access.",
                "link": "https://baham.cloud/en/dashboard"
            }, status=status.HTTP_200_OK)

        # 3. Check for new application updates based on platform (osx)
        platform_map = {
            'a': AppVersion.AppTypes.ANDROID,
            'android': AppVersion.AppTypes.ANDROID,
            'i': AppVersion.AppTypes.IOS,
            'ios': AppVersion.AppTypes.IOS,
            'w': AppVersion.AppTypes.WINDOWS,
            'windows': AppVersion.AppTypes.WINDOWS,
            'm': AppVersion.AppTypes.MAC,
            'mac': AppVersion.AppTypes.MAC,
            'macos': AppVersion.AppTypes.MAC,
            'l': AppVersion.AppTypes.LINUX,
            'linux': AppVersion.AppTypes.LINUX,
        }

        mapped_type = platform_map.get(osx)
        if mapped_type:
            latest_app = AppVersion.objects.filter(type=mapped_type).order_by('-created_at').first()
            if latest_app and self._is_newer_version(latest_app.version, osv):
                default_links = {
                    AppVersion.AppTypes.ANDROID: "https://play.google.com/store/apps/details?id=com.baham.cloud",
                    AppVersion.AppTypes.WINDOWS: "https://apps.microsoft.com/",
                }
                final_link = latest_app.download_link or default_links.get(mapped_type, "https://baham.cloud/en/pages/3/")

                return Response({
                    "status": "action_required",
                    "type": "update",
                    "is_force": latest_app.is_force,
                    "title": f"New Update Available (v{latest_app.version})",
                    "description": "A newer version of Baham Cloud is available with performance improvements and security enhancements. Please update your app.",
                    "link": final_link
                }, status=status.HTTP_200_OK)

        # 4. Everything is normal and active
        return Response({
            "status": "ok",
            "type": "normal",
            "title": "Service Active",
            "description": "Your subscription is active and your application is up to date.",
            "link": ""
        }, status=status.HTTP_200_OK)

    def _is_newer_version(self, server_ver, client_ver):
        try:
            clean_server = server_ver.split('+')[0].strip()
            clean_client = client_ver.split('+')[0].strip()
            return pkg_version.parse(clean_server) > pkg_version.parse(clean_client)
        except Exception:
            return server_ver.strip() != client_ver.strip()


class Signup(APIView):
    def post(self, request):
        try:
            serializer = SignupSerializer(data=request.data)
            if serializer.is_valid():
                v_data = serializer.validated_data

                if User.objects.filter(username=v_data['username']).exists():
                    return Response({'message': 'This username is already taken.'}, status=status.HTTP_400_BAD_REQUEST)

                with transaction.atomic():
                    user = User.objects.create_user(
                        username=v_data['username'],
                        password=v_data['password'],
                    )
                    UserProfile.objects.create(
                        profile=user,
                        phone_number=v_data['number'],
                    )

                return Response({'message': 'Account created successfully.'}, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            fname = os.path.split(exc_tb.tb_frame.f_code.co_filename)[1]
            print(exc_type, fname, exc_tb.tb_lineno)
            return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class Signin(APIView):
    def post(self, request):
        try:
            username = request.data.get('username')
            password = request.data.get('password')
            device_id = (request.data.get('device_id') or '').strip()
            model_name = request.data.get('model_name')
            client_ip = get_client_ip(request)

            # 1. Check if IP or device is blocked before authentication
            if is_client_blocked(ip_address=client_ip, device_id=device_id):
                return Response(
                    {"message": "Access for this device and IP has been blocked due to repeated failed login attempts."},
                    status=status.HTTP_403_FORBIDDEN
                )

            user = None
            if UserProfile.objects.filter(profile__username=username).exists():
                user = authenticate(request, username=username, password=password)
            elif UserProfile.objects.filter(phone_number=username).exists():
                usr = UserProfile.objects.get(phone_number=username)
                user = authenticate(request, username=usr.profile.username, password=password)

            # 2. Register failed attempt if username or password is invalid
            if not user:
                just_blocked = register_failed_login(ip_address=client_ip, device_id=device_id)
                if just_blocked:
                    return Response(
                        {"message": "Your IP and device have been blocked after 5 failed password attempts."},
                        status=status.HTTP_403_FORBIDDEN
                    )
                return Response(
                    {"message": "Invalid username or password."},
                    status=status.HTTP_401_UNAUTHORIZED
                )

            # 3. Reset failed attempt counter on successful login
            reset_failed_attempts(ip_address=client_ip, device_id=device_id)

            try:
                target_username = str(user.username)
                panel_info = PanelManager.get_user_info(target_username)
            except Exception:
                traceback.print_exc()
                return Response({"message": "Internal error while processing panel information."}, status=500)

            if not panel_info:
                return Response({
                    "message": "Unable to connect to the panel server or account not found."
                }, status=status.HTTP_502_BAD_GATEWAY)

            if panel_info.get('status') == 'disabled':
                return Response(
                    {"message": "Your account has been disabled by the administrator."},
                    status=status.HTTP_403_FORBIDDEN
                )

            token, _ = Token.objects.get_or_create(user=user)

            if device_id:
                user_profile = UserProfile.objects.filter(profile=user).first()
                if user_profile:
                    service_prof, _ = ServiceProfile.objects.get_or_create(profile=user_profile)
                    connection, created = Connection.objects.get_or_create(
                        service_profile=service_prof,
                        device_id=device_id,
                        defaults={'model_name': model_name or "Unknown"}
                    )
                    if not created and model_name:
                        connection.model_name = model_name
                        connection.save()

                    if connection.is_blocked:
                        return Response(
                            {"message": "Access for this device has been blocked on this account."},
                            status=status.HTTP_403_FORBIDDEN
                        )

            links = panel_info.get('links', [])
            total_limit = panel_info.get('data_limit', 0)
            used_traffic = panel_info.get('used_traffic', 0)

            remaining_bytes = max(0, total_limit - used_traffic) if total_limit > 0 else 0
            remaining_gb = round(remaining_bytes / (1024 ** 3), 2) if total_limit else 0

            country_map = {
                "GE": "Germany", "NL": "Netherlands", "TR": "Turkey", "US": "United States", "FI": "Finland"
            }

            configs = []
            for index, link in enumerate(links):
                category = "V2Ray"
                if link.startswith("vless://"): category = "VLESS"
                elif link.startswith("vmess://"): category = "VMESS"
                elif link.startswith("trojan://"): category = "Trojan"

                parsed_url = urllib.parse.urlparse(link)
                fragment = parsed_url.fragment

                server_name = f"Server {index + 1}"
                country = "Unknown"

                if fragment:
                    decoded_fragment = urllib.parse.unquote(fragment)
                    match = re.search(r'\((.*?)\)', decoded_fragment)
                    if match:
                        country_code = match.group(1).upper()
                        country = country_map.get(country_code, country_code)
                        server_name = decoded_fragment.split(" (")[0]
                    else:
                        server_name = decoded_fragment

                configs.append({
                    "id": index,
                    "value": link,
                    "category_name": category,
                    "remainingVolume": remaining_gb,
                    "server_name": server_name,
                    "country": country
                })

            return Response({
                'token': token.key,
                'configs': configs,
                'username': user.username,
                'data_limit': total_limit,
                'remaining_bytes': remaining_bytes,
                'message': "Welcome"
            }, status=status.HTTP_200_OK)

        except Exception as e:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            fname = os.path.split(exc_tb.tb_frame.f_code.co_filename)[1]
            print(exc_type, fname, exc_tb.tb_lineno)
            return Response({'error': f'Internal server error: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class UserVolumeStatus(APIView):
    def get(self, request, username):
        try:
            panel_info = PanelManager.get_user_info(username)
            if not panel_info:
                return Response({"status": "error", "message": "User not found."}, status=status.HTTP_404_NOT_FOUND)

            total_limit = panel_info.get('data_limit', 0)
            used_traffic = panel_info.get('used_traffic', 0)
            remaining_bytes = max(0, total_limit - used_traffic) if total_limit > 0 else 0

            return Response({
                "status": "success",
                "username": username,
                "data_limit": total_limit,
                "used_traffic": used_traffic,
                "remaining_bytes": remaining_bytes
            }, status=status.HTTP_200_OK)

        except Exception:
            return Response(
                {"status": "error", "message": "Internal Server Error"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class UserProfileView(APIView):
    def get(self, request, username):
        try:
            user_profile = UserProfile.objects.select_related('profile', 'referred_by__user').filter(
                profile__username=username
            ).first()

            panel_info = PanelManager.get_user_info(username)
            if not panel_info:
                return Response({"error": "Service profile not found."}, status=status.HTTP_404_NOT_FOUND)

            subscription = UserSubscription.objects.select_related('plan').filter(
                user__username=username
            ).order_by('-start_date').first()

            links = panel_info.get('links', [])
            total_limit = panel_info.get('data_limit', 0)
            used_traffic = panel_info.get('used_traffic', 0)

            remaining_bytes = max(0, total_limit - used_traffic) if total_limit > 0 else 0
            remaining_gb = round(remaining_bytes / (1024 ** 3), 2) if total_limit else 0

            country_map = {
                "GE": "Germany", "NL": "Netherlands", "TR": "Turkey",
                "US": "United States", "FI": "Finland"
            }

            configs = []
            for index, link in enumerate(links):
                category = "V2Ray"
                if link.startswith("vless://"): category = "VLESS"
                elif link.startswith("vmess://"): category = "VMESS"
                elif link.startswith("trojan://"): category = "Trojan"

                parsed_url = urllib.parse.urlparse(link)
                fragment = parsed_url.fragment

                server_name = f"Server {index + 1}"
                country = "Unknown"

                if fragment:
                    decoded_fragment = urllib.parse.unquote(fragment)
                    match = re.search(r'\((.*?)\)', decoded_fragment)
                    if match:
                        country_code = match.group(1).upper()
                        country = country_map.get(country_code, country_code)
                        server_name = decoded_fragment.split(" (")[0]
                    else:
                        server_name = decoded_fragment

                configs.append({
                    "id": index,
                    "value": link,
                    "category_name": category,
                    "remainingVolume": remaining_gb,
                    "server_name": server_name,
                    "country": country
                })

            subscription_data = None
            if subscription:
                subscription_data = {
                    "plan": subscription.plan.title if subscription.plan else None,
                    "start_date": subscription.start_date.isoformat() if subscription.start_date else None,
                    "expire_date": subscription.expire_date.isoformat() if subscription.expire_date else None,
                    "is_active": subscription.is_active,
                }

            return Response({
                "username": username,
                "phone_number": str(user_profile.phone_number) if (user_profile and user_profile.phone_number) else "No phone number",
                "type": user_profile.type if user_profile else UserProfile.UserType.REGULAR,
                "referred_by": user_profile.referred_by.code if (user_profile and user_profile.referred_by) else None,
                "subscription": subscription_data,
                "data_limit": total_limit,
                "used_traffic": used_traffic,
                "configs": configs,
            }, status=status.HTTP_200_OK)

        except Exception as e:
            exc_type, exc_obj, exc_tb = sys.exc_info()
            fname = os.path.split(exc_tb.tb_frame.f_code.co_filename)[1]
            print(exc_type, fname, exc_tb.tb_lineno)
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class DeviceSessionView(APIView):
    def get(self, request, username):
        try:
            service_prof = ServiceProfile.objects.filter(profile__profile__username=username).first()

            if not service_prof:
                return Response({"devices": []}, status=status.HTTP_200_OK)

            devices_data = []
            for conn in service_prof.connections.all():
                devices_data.append({
                    "device_id": conn.device_id,
                    "model_name": conn.model_name,
                    "is_blocked": conn.is_blocked,
                    "traffic_used": conn.traffic_used
                })
            return Response({"devices": devices_data}, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ToggleBlockDeviceView(APIView):
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        device_id = request.data.get("device_id")
        if not device_id:
            return Response({"error": "Device ID is required."}, status=status.HTTP_400_BAD_REQUEST)

        target_username = request.data.get("username")
        if target_username and (request.user.is_staff or request.user.is_superuser):
            service_prof = ServiceProfile.objects.filter(profile__profile__username=target_username).first()
        else:
            service_prof = ServiceProfile.objects.filter(profile__profile=request.user).first()

        if not service_prof:
            return Response({"error": "Service profile not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            connection = Connection.objects.get(service_profile=service_prof, device_id=device_id)
            connection.is_blocked = not connection.is_blocked
            connection.save()

            return Response({
                "message": "Device status updated successfully.",
                "is_blocked": connection.is_blocked
            }, status=status.HTTP_200_OK)
        except Connection.DoesNotExist:
            return Response({"error": "Device not found under this account."}, status=status.HTTP_404_NOT_FOUND)


class UpdateDeviceUsageView(APIView):
    def post(self, request, *args, **kwargs):
        username = request.data.get("username")
        device_id = request.data.get("device_id")
        bytes_used = request.data.get("bytes_used", 0)

        if not username or not device_id:
            return Response({"error": "Username and device ID are required."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            service_prof = ServiceProfile.objects.filter(profile__profile__username=username).first()
            if not service_prof:
                return Response({"error": "User profile not found."}, status=status.HTTP_404_NOT_FOUND)

            connection = service_prof.connections.filter(device_id=device_id).first()
            if not connection:
                return Response({"error": "Device is not linked to this account."}, status=status.HTTP_404_NOT_FOUND)

            connection.traffic_used += int(bytes_used)
            connection.save()

            return Response({"message": "Device usage updated successfully."}, status=status.HTTP_200_OK)
        except Exception as e:
            print(e)
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ChangePasswordView(APIView):
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={'request': request})
        if serializer.is_valid():
            user = request.user
            user.set_password(serializer.validated_data['new_password'])
            user.save()

            update_session_auth_hash(request, user)

            Token.objects.filter(user=user).delete()
            new_token = Token.objects.create(user=user)

            return Response({
                "message": "Password changed successfully.",
                "token": new_token.key
            }, status=status.HTTP_200_OK)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class AppSignupView(APIView):
    def get(self, request):
        plans = MainPlansLayout.objects.filter(is_active=True).order_by('price')
        plans_data = [
            {
                "id": p.id,
                "title": p.title,
                "price": f"{int(p.price):,}",
                "duration_days": p.duration_days,
                "volume_gb": p.volume_gb
            }
            for p in plans
        ]
        return Response({"plans": plans_data}, status=status.HTTP_200_OK)

    def post(self, request):
        client_ip = get_client_ip(request)
        raw_device_id = (request.data.get('device_id') or '').strip()

        if is_client_blocked(ip_address=client_ip, device_id=raw_device_id):
            return Response({
                "message": "Access for this device and IP has been blocked."
            }, status=status.HTTP_403_FORBIDDEN)

        serializer = AppSignupSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        username = data['username']
        password = data['password']
        phone_number = data.get('phone_number')
        plan = MainPlansLayout.objects.get(id=data['plan_id'])
        referral_code = data.get('referral_code')
        device_id = data['device_id'].strip()
        model_name = data.get('model_name', 'Unknown')

        is_free_plan = (plan.price == 0)

        # 1. Enforce limit of only one free trial account per device (device_id)
        if is_free_plan:
            has_used_free_trial = Connection.objects.filter(
                device_id=device_id,
                service_profile__profile__profile__orders__plan_price=0
            ).exists()

            if has_used_free_trial:
                return Response({
                    "message": "A free trial subscription has already been created on this device. Please select a commercial plan."
                }, status=status.HTTP_403_FORBIDDEN)

        try:
            with transaction.atomic():
                # 2. Find referring marketer if referral code is provided
                marketer = None
                if referral_code:
                    marketer = MarketerProfile.objects.filter(code=referral_code, is_active=True).first()

                # 3. Create Django User and UserProfile
                user = User.objects.create_user(username=username, password=password)
                user_profile = UserProfile.objects.create(
                    profile=user,
                    phone_number=phone_number,
                    type=UserProfile.UserType.REGULAR,
                    referred_by=marketer
                )

                # 4. Register device for the user's service profile
                service_prof, _ = ServiceProfile.objects.get_or_create(profile=user_profile)
                Connection.objects.get_or_create(
                    service_profile=service_prof,
                    device_id=device_id,
                    defaults={'model_name': model_name}
                )

                # 5. Calculate price and referral discount
                plan_price = plan.price
                discount_amount = 0
                if marketer and not is_free_plan:
                    discount_amount = (plan_price * marketer.discount_rate) / 100
                final_amount = max(0, plan_price - discount_amount)

                # Issue authentication token for the application
                token, _ = Token.objects.get_or_create(user=user)

                # ========================================================
                # Case A: Free Plan -> Instant activation in panel & system
                # ========================================================
                if is_free_plan:
                    now_ts = int(time.time())
                    expire_ts = now_ts + (plan.duration_days * 86400)

                    marzban_res = PanelManager.create_user(
                        username=username,
                        data_limit_gb=plan.volume_gb,
                        expire_timestamp=expire_ts
                    )

                    if not marzban_res:
                        raise Exception("Error communicating with infrastructure server to activate the free plan.")

                    order = Order.objects.create(
                        user=user,
                        plan=plan,
                        plan_price=0,
                        discount_amount=0,
                        final_amount=0,
                        is_first_order=True,
                        status=Order.StatusChoices.COMPLETED,
                        gateway_name=Order.GatewayChoices.MARKET
                    )

                    expire_dt = datetime.datetime.fromtimestamp(expire_ts, tz=datetime.timezone.utc)
                    UserSubscription.objects.create(
                        user=user,
                        plan=plan,
                        order=order,
                        expire_date=expire_dt,
                        total_volume_gb=plan.volume_gb,
                        is_active=True,
                        subscription_url=marzban_res.get('subscription_url')
                    )

                    configs = self._extract_configs(marzban_res)

                    return Response({
                        "message": "Registration completed and your free subscription has been activated.",
                        "is_free": True,
                        "requires_payment": False,
                        "token": token.key,
                        "username": user.username,
                        "order_id": str(order.id),
                        "configs": configs
                    }, status=status.HTTP_201_CREATED)

                # ========================================================
                # Case B: Paid Plan -> Register as Pending Order
                # ========================================================
                else:
                    order = Order.objects.create(
                        user=user,
                        plan=plan,
                        plan_price=plan_price,
                        discount_amount=discount_amount,
                        final_amount=final_amount,
                        is_first_order=True,
                        status=Order.StatusChoices.PENDING,
                        gateway_name=Order.GatewayChoices.ZARINPAL
                    )

                    return Response({
                        "message": "Registration successful. Your order has been created and is awaiting payment.",
                        "is_free": False,
                        "requires_payment": True,
                        "token": token.key,
                        "username": user.username,
                        "order": {
                            "id": str(order.id),
                            "plan_title": plan.title,
                            "plan_price": plan_price,
                            "discount_amount": discount_amount,
                            "final_amount": final_amount,
                            "status": order.status
                        },
                        "configs": []
                    }, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {"message": f"Registration error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def _extract_configs(self, panel_info):
        links = panel_info.get('links', [])
        total_limit = panel_info.get('data_limit', 0)
        used_traffic = panel_info.get('used_traffic', 0)
        remaining_bytes = max(0, total_limit - used_traffic) if total_limit > 0 else 0
        remaining_gb = round(remaining_bytes / (1024 ** 3), 2) if total_limit else 0

        country_map = {
            "GE": "Germany", "NL": "Netherlands", "TR": "Turkey",
            "US": "United States", "FI": "Finland"
        }

        configs = []
        for index, link in enumerate(links):
            category = "V2Ray"
            if link.startswith("vless://"): category = "VLESS"
            elif link.startswith("vmess://"): category = "VMESS"
            elif link.startswith("trojan://"): category = "Trojan"

            parsed_url = urllib.parse.urlparse(link)
            fragment = parsed_url.fragment
            server_name = f"Server {index + 1}"
            country = "Unknown"

            if fragment:
                decoded_fragment = urllib.parse.unquote(fragment)
                match = re.search(r'\((.*?)\)', decoded_fragment)
                if match:
                    country_code = match.group(1).upper()
                    country = country_map.get(country_code, country_code)
                    server_name = decoded_fragment.split(" (")[0]
                else:
                    server_name = decoded_fragment

            configs.append({
                "id": index,
                "value": link,
                "category_name": category,
                "remainingVolume": remaining_gb,
                "server_name": server_name,
                "country": country
            })
        return configs