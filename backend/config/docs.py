"""Scalar OpenAPI reference UI for the Sheetflow 360 API."""

from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

# Pin the CDN build so docs stay stable across Scalar releases.
_SCALAR_ESM = "https://cdn.jsdelivr.net/npm/@scalar/api-reference@1.87.0/esm.js"

_SCALAR_HTML = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Sheetflow 360 API</title>
    <style>
      html, body {{ margin: 0; padding: 0; height: 100%; }}
      #app {{ height: 100%; min-height: 100vh; }}
    </style>
  </head>
  <body>
    <div id="app"></div>
    <script type="module">
      import {{ createApiReference }} from "{_SCALAR_ESM}";

      createApiReference("#app", {{
        url: "/api/schema/?format=json",
        theme: "default",
        layout: "modern",
        hideModels: false,
        hideDownloadButton: false,
      }});
    </script>
  </body>
</html>
"""


@extend_schema(exclude=True)
class ScalarDocsView(APIView):
    """Serve the Scalar API reference. OpenAPI JSON stays at /api/schema/."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return HttpResponse(_SCALAR_HTML, content_type="text/html; charset=utf-8")
