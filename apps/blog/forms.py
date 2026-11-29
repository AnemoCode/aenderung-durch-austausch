import bleach
from django import forms
from django.utils.html import strip_tags
from django.utils.translation import gettext_lazy as _

from .models import Comment, Topic, TopicPart

_BODY_ALLOWED_TAGS = [
    'p', 'br',
    'h2', 'h3',
    'strong', 'em', 'u', 's',
    'ul', 'ol', 'li',
    'blockquote', 'pre', 'code',
    'a', 'span',
]
_BODY_ALLOWED_ATTRS = {
    'a': ['href', 'title', 'rel'],
    'pre': ['class', 'spellcheck'],
    'p': ['class'],
    'li': ['class'],
    'ol': ['class'],
    'ul': ['class'],
    'span': ['class'],
}


class CommentForm(forms.ModelForm):
    """A new comment, optionally quoting one topic part or one comment.

    The quote fields are hidden inputs that the "Zitieren" buttons fill in.
    Only parts and visible comments of `topic` are valid choices, so a
    reference to another topic fails as an invalid choice.
    """

    class Meta:
        model = Comment
        fields = ["body", "reference_part", "reference_comment", "quoted_text"]
        labels = {
            "body": _("Dein Kommentar"),
        }
        widgets = {
            "body": forms.Textarea(
                attrs={"rows": 3, "placeholder": _("Schreibe einen Kommentar…")}
            ),
            "reference_part": forms.HiddenInput,
            "reference_comment": forms.HiddenInput,
            "quoted_text": forms.HiddenInput,
        }

    def __init__(self, *args, topic, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reference_part"].queryset = TopicPart.objects.filter(topic=topic)
        self.fields["reference_comment"].queryset = Comment.objects.visible().filter(topic=topic)

    def clean(self):
        cleaned = super().clean()
        part = cleaned.get("reference_part")
        comment = cleaned.get("reference_comment")
        if part and comment:
            raise forms.ValidationError(_("Ein Kommentar kann sich nur auf eine Stelle beziehen."))
        # A quote without a source can't be linked or checked, so drop it.
        if not part and not comment:
            cleaned["quoted_text"] = ""
        return cleaned


class TopicPartCreateForm(forms.Form):
    """Single form that creates a TopicPart and optionally a new Topic."""

    topic = forms.ModelChoiceField(
        queryset=Topic.objects.all().order_by("title"),
        required=False,
        label=_("Bestehendes Thema"),
        empty_label=_("– Neues Thema anlegen –"),
    )
    new_topic_title = forms.CharField(
        max_length=200,
        required=False,
        label=_("Titel des neuen Themas"),
    )
    heading = forms.CharField(
        max_length=300,
        required=True,
        label=_("Unterüberschrift"),
    )
    body = forms.CharField(
        required=True,
        label=_("Inhalt"),
        widget=forms.Textarea(attrs={"rows": 12}),
    )
    tags = forms.CharField(
        required=False,
        label=_("Tags"),
        help_text=_('Kommagetrennt, z. B. "klima, mobilitaet"'),
    )

    def clean_body(self):
        raw = self.cleaned_data.get('body', '')
        sanitized = bleach.clean(raw, tags=_BODY_ALLOWED_TAGS, attributes=_BODY_ALLOWED_ATTRS, strip=True)
        if not strip_tags(sanitized).strip():
            raise forms.ValidationError(_('Bitte gib einen Inhalt ein.'))
        return sanitized

    def clean(self):
        cleaned = super().clean()
        topic = cleaned.get("topic")
        new_title = (cleaned.get("new_topic_title") or "").strip()

        if topic and new_title:
            raise forms.ValidationError(
                _(
                    "Wähle entweder ein bestehendes Thema oder lege ein neues an — nicht beides."
                )
            )
        if not topic and not new_title:
            raise forms.ValidationError(
                _(
                    "Bitte wähle ein bestehendes Thema oder gib einen Titel für ein neues Thema ein."
                )
            )
        if new_title:
            exists = Topic.objects.filter(title__iexact=new_title).exists()
            if exists:
                self.add_error(
                    "new_topic_title",
                    _(
                        "Ein Thema mit diesem Titel existiert bereits — bitte wähle es oben aus der Liste."
                    ),
                )
        cleaned["new_topic_title"] = new_title
        return cleaned

    def parsed_tags(self):
        raw = self.cleaned_data.get("tags") or ""
        return [t.strip() for t in raw.split(",") if t.strip()]


class TopicPartEditForm(forms.Form):
    """Form to edit an existing TopicPart (heading, body, tags only)."""

    heading = forms.CharField(
        max_length=300,
        required=True,
        label=_("Unterüberschrift"),
    )
    body = forms.CharField(
        required=True,
        label=_("Inhalt"),
        widget=forms.Textarea(attrs={"rows": 12}),
    )
    tags = forms.CharField(
        required=False,
        label=_("Tags"),
        help_text=_('Kommagetrennt, z. B. "klima, mobilitaet"'),
    )

    def parsed_tags(self):
        raw = self.cleaned_data.get("tags") or ""
        return [t.strip() for t in raw.split(",") if t.strip()]
