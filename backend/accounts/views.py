from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from drf_spectacular.utils import OpenApiExample, OpenApiTypes, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView


def user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "is_staff": user.is_staff,
        "is_active": user.is_active,
    }


def _credentials_serializer(name: str):
    return inline_serializer(
        name=name,
        fields={
            "username": serializers.CharField(),
            "password": serializers.CharField(),
        },
    )


def _user_serializer(name: str):
    return inline_serializer(
        name=name,
        fields={
            "id": serializers.IntegerField(),
            "username": serializers.CharField(),
            "is_staff": serializers.BooleanField(),
            "is_active": serializers.BooleanField(),
        },
    )


class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(
        tags=["auth"],
        request=_credentials_serializer("AuthLoginCredentials"),
        responses={
            200: inline_serializer(
                name="AuthLoginResponse",
                fields={
                    "token": serializers.CharField(),
                    "user": _user_serializer("AuthLoginUser"),
                },
            ),
            401: inline_serializer(name="AuthError", fields={"detail": serializers.CharField()}),
        },
        examples=[
            OpenApiExample(
                "Login",
                value={"username": "admin", "password": "your-password"},
                request_only=True,
            ),
        ],
    )
    def post(self, request):
        username = str(request.data.get("username") or "").strip()
        password = str(request.data.get("password") or "")
        user = authenticate(request, username=username, password=password)
        if user is None or not user.is_active:
            return Response({"detail": "Username or password is incorrect."}, status=status.HTTP_401_UNAUTHORIZED)
        token, _ = Token.objects.get_or_create(user=user)
        return Response({"token": token.key, "user": user_payload(user)})


class VerifyPasswordView(APIView):
    """Confirm the signed-in admin password. A wrong password does not end the session."""

    @extend_schema(
        tags=["auth"],
        request=_credentials_serializer("AuthVerifyCredentials"),
        responses={200: inline_serializer(name="AuthOk", fields={"ok": serializers.BooleanField()})},
    )
    def post(self, request):
        username = str(request.data.get("username") or "").strip()
        password = str(request.data.get("password") or "")
        if request.user.username != username or not request.user.is_staff or not request.user.check_password(password):
            return Response({"detail": "Admin username or password is incorrect."}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"ok": True})


class LogoutView(APIView):
    @extend_schema(
        tags=["auth"],
        request=None,
        responses={200: inline_serializer(name="LogoutOk", fields={"ok": serializers.BooleanField()})},
    )
    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response({"ok": True})


class MeView(APIView):
    @extend_schema(tags=["auth"], responses={200: _user_serializer("AuthMeUser")})
    def get(self, request):
        return Response(user_payload(request.user))


class UserListCreateView(APIView):
    permission_classes = [IsAdminUser]

    @extend_schema(tags=["auth"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        users = User.objects.order_by("username")
        return Response([user_payload(user) for user in users])

    @extend_schema(
        tags=["auth"],
        request=inline_serializer(
            name="AuthUserCreate",
            fields={
                "username": serializers.CharField(),
                "password": serializers.CharField(),
                "is_staff": serializers.BooleanField(required=False),
            },
        ),
        responses={201: _user_serializer("AuthCreatedUser")},
    )
    def post(self, request):
        username = str(request.data.get("username") or "").strip()
        password = str(request.data.get("password") or "")
        if not username or not password:
            return Response({"detail": "Username and password are required."}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(username=username).exists():
            return Response({"detail": "That username is already in use."}, status=status.HTTP_400_BAD_REQUEST)
        if len(password) < 8:
            return Response({"detail": "Password must be at least 8 characters."}, status=status.HTTP_400_BAD_REQUEST)
        user = User.objects.create_user(
            username=username,
            password=password,
            is_staff=bool(request.data.get("is_staff")),
        )
        return Response(user_payload(user), status=status.HTTP_201_CREATED)


class UserDetailView(APIView):
    permission_classes = [IsAdminUser]

    @extend_schema(
        tags=["auth"],
        request=inline_serializer(
            name="AuthUserUpdate",
            fields={
                "is_active": serializers.BooleanField(required=False),
                "is_staff": serializers.BooleanField(required=False),
                "password": serializers.CharField(required=False),
            },
        ),
        responses={200: _user_serializer("AuthUpdatedUser")},
    )
    def patch(self, request, user_id: int):
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return Response({"detail": "User not found."}, status=status.HTTP_404_NOT_FOUND)
        if user.pk == request.user.pk and request.data.get("is_active") is False:
            return Response({"detail": "You cannot deactivate the account you are using."}, status=status.HTTP_400_BAD_REQUEST)
        if "is_active" in request.data:
            user.is_active = bool(request.data.get("is_active"))
        if "is_staff" in request.data:
            user.is_staff = bool(request.data.get("is_staff"))
        password = str(request.data.get("password") or "")
        if password:
            if len(password) < 8:
                return Response({"detail": "Password must be at least 8 characters."}, status=status.HTTP_400_BAD_REQUEST)
            user.set_password(password)
        user.save()
        return Response(user_payload(user))
