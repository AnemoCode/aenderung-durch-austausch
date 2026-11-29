from django.urls import path

from . import views

app_name = 'moderation'

urlpatterns = [
    path('', views.DashboardView.as_view(), name='dashboard'),
    path('sperren/', views.BanCreateView.as_view(), name='ban_create'),
    path('sperren/<int:pk>/aufheben/', views.BanLiftView.as_view(), name='ban_lift'),
    path(
        'kommentare/<int:pk>/wiederherstellen/',
        views.CommentRestoreView.as_view(),
        name='comment_restore',
    ),
]
