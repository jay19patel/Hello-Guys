from django import forms

from google_workspace.models import GoogleAccount, GoogleFile
from google_workspace.services import MAX_UPLOAD_BYTES, SHARE_ROLES


class GoogleCredentialsForm(forms.ModelForm):
    """OAuth app credentials from Google Cloud Console (APIs & Services > Credentials > OAuth client ID)."""

    new_client_secret = forms.CharField(
        required=False,
        label="Client secret",
        widget=forms.PasswordInput(render_value=False),
        help_text="Saved encrypted and never shown again. Leave blank to keep the current one.",
    )

    class Meta:
        model = GoogleAccount
        fields = ["client_id", "calendar_id"]
        help_texts = {"calendar_id": "Automatically locked to the connected Google account email (read-only)."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cal = self.fields["calendar_id"]
        cal.disabled = True
        cal.widget.attrs["class"] = "opacity-75 cursor-not-allowed bg-subtle/60"
        if self.instance and self.instance.is_connected and self.instance.email:
            self.initial["calendar_id"] = self.instance.email
            self.instance.calendar_id = self.instance.email

    def save(self, commit=True):
        account = super().save(commit=False)
        creds_changed = "client_id" in self.changed_data or bool(self.cleaned_data.get("new_client_secret", "").strip())
        if secret := self.cleaned_data.get("new_client_secret", "").strip():
            account.client_secret = secret
        if creds_changed:
            # A previous OAuth client's refresh token cannot be used cleanly with new client credentials.
            account.refresh_token_encrypted = ""
            account.last_error = ""
        if commit:
            account.save()
        return account


class DriveFileForm(forms.Form):
    kind = forms.ChoiceField(
        choices=[(k, label) for k, label in GoogleFile.Kind.choices if k != GoogleFile.Kind.FILE],
        initial=GoogleFile.Kind.DOCUMENT,
    )
    name = forms.CharField(max_length=200)


class UploadForm(forms.Form):
    file = forms.FileField()

    def clean_file(self):
        f = self.cleaned_data["file"]
        if f.size > MAX_UPLOAD_BYTES:
            raise forms.ValidationError("Files up to 25 MB.")
        return f


class ShareForm(forms.Form):
    target = forms.CharField(max_length=128, widget=forms.HiddenInput)
    email = forms.EmailField()
    role = forms.ChoiceField(choices=[(r, r.title()) for r in SHARE_ROLES], initial="reader")
