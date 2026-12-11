from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse

from .services import get_rate


@login_required
def rate_api(request):
    """Live rate widget for the expense form (FX-6)."""
    from_cur = request.GET.get("from", "").upper()
    to_cur = request.GET.get("to", "").upper()
    allowed = set(settings.SUPPORTED_CURRENCIES)
    if from_cur not in allowed or to_cur not in allowed:
        return JsonResponse({"ok": False, "error": "unsupported currency"}, status=400)
    result = get_rate(from_cur, to_cur)
    if result is None:
        return JsonResponse({"ok": False, "error": "no_rate"})
    return JsonResponse(
        {
            "ok": True,
            "rate": str(result.rate.quantize(result.rate.__class__("0.00000001"))),
            "source": result.source,
            "timestamp": result.timestamp.isoformat(),
            "stale": result.stale,
        }
    )
