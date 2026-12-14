from django.contrib import admin

from .models import *

# Register your models here.

admin.site.register(UserProfile)
@admin.register(BlockedClient)
class BlockedClientAdmin(admin.ModelAdmin):
    list_display = ('ip_address', 'device_id', 'failed_attempts', 'is_blocked', 'blocked_until', 'last_attempt')
    list_filter = ('is_blocked',)
    search_fields = ('ip_address', 'device_id')