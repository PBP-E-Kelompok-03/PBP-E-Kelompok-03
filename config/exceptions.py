from rest_framework.views import exception_handler


def _first_message(data):
    """Ambil satu pesan yang mudah dibaca dari data error DRF."""
    if isinstance(data, dict):
        if "detail" in data:
            return _first_message(data["detail"])
        for value in data.values():
            return _first_message(value)
    if isinstance(data, (list, tuple)) and data:
        return _first_message(data[0])
    return str(data)


def api_exception_handler(exc, context):
    """Handler error global: semua error API selalu punya kunci `error`.

    Format ini sama dengan error yang dikembalikan view modul lain,
    sehingga aplikasi mobile cukup membaca satu kunci.
    """
    response = exception_handler(exc, context)
    if response is not None and isinstance(response.data, dict) and "error" not in response.data:
        response.data["error"] = _first_message(response.data)
    return response
