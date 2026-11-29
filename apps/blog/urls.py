from django.urls import path

from . import views

app_name = "blog"

urlpatterns = [
    path("", views.TopicListView.as_view(), name="index"),
    path("posts/new/", views.TopicPartCreateView.as_view(), name="post_create"),
    path("posts/<int:pk>/edit/", views.TopicPartUpdateView.as_view(), name="post_edit"),
    path("topics/<slug:slug>/", views.TopicDetailView.as_view(), name="topic_detail"),
    path("topics/<slug:slug>/like/", views.topic_like_toggle, name="topic_like_toggle"),
    path(
        "topics/<slug:slug>/comments/<int:pk>/delete/",
        views.CommentDeleteView.as_view(),
        name="comment_delete",
    ),
    path(
        "topics/<slug:slug>/comments/<int:pk>/pin/",
        views.CommentPinToggleView.as_view(),
        name="comment_pin_toggle",
    ),
    path(
        "topics/<slug:slug>/comments/<int:pk>/like/",
        views.comment_like_toggle,
        name="comment_like_toggle",
    ),
    path(
        "topics/<slug:slug>/parts/<int:pk>/like/",
        views.part_like_toggle,
        name="part_like_toggle",
    ),
    path("merken/<str:kind>/<int:pk>/", views.bookmark_toggle, name="bookmark_toggle"),
    path("posts/<int:pk>/", views.PostDetailRedirectView.as_view(), name="post_detail"),
]
