from django.urls import path
from .views import *

urlpatterns = [
    path('api/v1/check-status/<str:username>/<str:osx>/<str:osv>/', CheckStatusView.as_view(), name='check_status'),
    path('api/v1/signup/', Signup.as_view(), name='signup'),
    path('api/v1/app-signup/', AppSignupView.as_view(), name='app_signup'),
    path('api/v1/signin/', Signin.as_view(), name='signin'),
    path('api/v1/vpn-usage/<str:username>/', UserVolumeStatus.as_view(), name='vpn_volume_status'),
    path('api/v1/user-profile/<str:username>/', UserProfileView.as_view(), name='user_profile'),

    path('api/v1/devices/update-usage/', UpdateDeviceUsageView.as_view(), name='update_device_usage'),
    path('api/v1/devices/toggle-block/', ToggleBlockDeviceView.as_view(), name='toggle_block_device'),

    path('api/v1/devices/<str:username>/', DeviceSessionView.as_view(), name='device_sessions'),
    path('api/v1/change-password/', ChangePasswordView.as_view(), name='api_change_password'),

]
