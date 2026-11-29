from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.translation import gettext_lazy as _

from .models import User, UserBan


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ['email']
    list_display = ['email', 'name', 'is_staff', 'is_active', 'date_joined']
    search_fields = ['email', 'name']
    list_filter = ['is_staff', 'is_active']

    fieldsets = [
        (None, {'fields': ['email', 'password']}),
        (_('Persönliche Daten'), {'fields': ['name']}),
        (_('Berechtigungen'), {'fields': ['is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions']}),
        (_('Wichtige Daten'), {'fields': ['last_login', 'date_joined']}),
    ]
    add_fieldsets = [
        (None, {
            'classes': ['wide'],
            'fields': ['email', 'name', 'password1', 'password2'],
        }),
    ]

    # BaseUserAdmin expects a `username_field`; map it to email
    readonly_fields = ['last_login', 'date_joined']

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            readonly.extend(['groups', 'user_permissions'])
        return readonly


@admin.register(UserBan)
class UserBanAdmin(admin.ModelAdmin):
    list_display = ['user', 'reason', 'starts_at', 'ends_at', 'lifted_at', 'banned_by']
    list_filter = ['lifted_at']
    search_fields = ['user__email', 'user__name', 'reason']
    autocomplete_fields = ['user', 'banned_by', 'lifted_by']
    ordering = ['-created_at']
