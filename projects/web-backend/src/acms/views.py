import requests
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 20.0


@csrf_exempt
@require_POST
def command(request, name: str) -> JsonResponse:
    """Forward a flight command to ACMS and relay its {"success", "message"} reply and status."""
    url = f"{settings.ACMS_COMMANDS_URL.rstrip('/')}/{name}"
    try:
        response = _post(url, request.body)
    except requests.Timeout:
        return _result(
            False, f"ACMS at {url} did not answer within {READ_TIMEOUT_S:.0f} s", 504
        )
    except requests.RequestException as e:
        return _result(False, f"cannot reach ACMS at {url}: {e}", 503)
    return _relay(response)


def _post(url: str, body: bytes) -> requests.Response:
    return requests.post(
        url,
        data=body or None,
        headers={"Content-Type": "application/json"},
        timeout=(CONNECT_TIMEOUT_S, READ_TIMEOUT_S),
    )


def _relay(response: requests.Response) -> JsonResponse:
    try:
        body = response.json()
        success, message = bool(body["success"]), str(body["message"])
    except (ValueError, KeyError, TypeError):
        message = f"unexpected reply from ACMS ({response.status_code}): {response.text[:200]}"
        return _result(False, message, 502)
    return _result(success, message, response.status_code)


def _result(success: bool, message: str, status: int) -> JsonResponse:
    return JsonResponse({"success": success, "message": message}, status=status)
