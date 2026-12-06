from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from core.crypto import decrypt, encrypt

# Owned by the engine / the fields above; a value here would clash or override them.
RESERVED_PARAMS = frozenset({"stream", "messages", "tools", "model", "api_key"})


class LLMModel(models.Model):
    """A LiteLLM model config: a chat model, the embedding model for knowledge-base vectors, or an image model."""

    class Kind(models.TextChoices):
        CHAT = "chat", "Chat"
        EMBEDDING = "embedding", "Embedding (knowledge base)"
        IMAGE = "image", "Image generation (Creative Studio)"

    name = models.CharField(max_length=64, unique=True)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.CHAT)
    model_id = models.CharField(max_length=200, help_text="LiteLLM id, e.g. ollama_chat/llama3.1:8b, gpt-4o-mini")
    api_base = models.URLField(blank=True)
    # Fernet-encrypted (core.crypto); set via the admin form, never shown back.
    api_key = models.TextField(blank=True)
    params = models.JSONField(
        default=dict,
        blank=True,
        help_text='Extra litellm kwargs, e.g. Ollama chat {"think": false, "num_ctx": 16384, "keep_alive": "30m"}. '
        'Embedding only: "query_prefix" / "document_prefix" (nomic-embed-text: "search_query: " / '
        '"search_document: "); set them before indexing, as changing them needs a re-index.',
    )
    min_score = models.FloatField(
        "Min similarity",
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Embedding only: chunks scoring below this are not used. Each model has its own scale "
        "(mistral-embed ~0.70); measure with: manage.py hello_guy_rag_probe. Blank: the assistant's rag_min_score.",
    )
    enabled = models.BooleanField(default=True)
    is_default = models.BooleanField(
        "Default model",
        default=False,
        help_text="Chat: used by every assistant that does not pick a model. "
        "Embedding: builds all knowledge-base vectors (changing it re-indexes every document).",
    )

    class Meta:
        verbose_name = "LLM model"

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        import litellm

        self.model_id = (self.model_id or "").strip()
        if self.model_id:
            try:
                litellm.get_llm_provider(self.model_id)
            except Exception:
                raise ValidationError(
                    {
                        "model_id": "Add the provider prefix, e.g. mistral/ministral-8b-2512, openai/gpt-4o-mini, "
                        "ollama_chat/llama3.1:8b (embedding: mistral/mistral-embed, ollama/nomic-embed-text)."
                    }
                ) from None
        if not isinstance(self.params, dict):
            raise ValidationError({"params": "Must be a JSON object."})
        if reserved := sorted(RESERVED_PARAMS & set(self.params)):
            raise ValidationError({"params": f"Set these in the fields above, not here: {', '.join(reserved)}."})

    def save(self, *args, **kwargs) -> None:
        super().save(*args, **kwargs)
        if self.is_default:  # one default per kind
            LLMModel.objects.filter(is_default=True, kind=self.kind).exclude(pk=self.pk).update(is_default=False)

    @classmethod
    def default(cls, kind: str = Kind.CHAT) -> "LLMModel | None":
        return cls.objects.filter(is_default=True, enabled=True, kind=kind).first()

    def connection_kwargs(self) -> dict:
        """api_base / api_key / extra params for litellm, shared by chat and embedding calls."""
        kwargs = dict(self.params or {})
        if self.api_base:
            kwargs["api_base"] = self.api_base
        if self.api_key and (key := self.get_api_key()):  # "" = undecryptable (logged): let litellm use its env var
            kwargs["api_key"] = key
        return kwargs

    def get_api_key(self) -> str:
        return decrypt(self.api_key)

    def set_api_key(self, raw: str) -> None:
        self.api_key = encrypt(raw)
