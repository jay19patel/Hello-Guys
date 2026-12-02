from django import forms


class ReplyForm(forms.Form):
    content = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Type a reply…"}))
