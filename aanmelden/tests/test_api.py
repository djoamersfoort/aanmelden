import datetime
import hashlib
import json
from unittest.mock import patch

import jwt
from jwt.exceptions import MissingRequiredClaimError

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase

from aanmelden.src.models import Slot, SpecialDate, UserInfo, Presence
from aanmelden.src.utils import get_access_token

DjoUser = get_user_model()


class ApiTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        # Create a normal user
        self.user = DjoUser.objects.create_user(
            username="idp-1",
            email="user@example.com",
            first_name="Test",
            last_name="User",
        )
        self.user_info = UserInfo.objects.create(
            user=self.user, days=3, account_type="lid"
        )

        # Create a superuser (begeleider)
        self.superuser = DjoUser.objects.create_superuser(
            username="idp-2",
            email="admin@example.com",
            first_name="Admin",
            last_name="User",
        )
        self.superuser_info = UserInfo.objects.create(
            user=self.superuser, days=7, account_type="begeleider"
        )

        # Create a slot for today
        self.today = datetime.date.today()
        day_name = self.today.strftime("%a").lower()
        self.slot = Slot.objects.create(
            name=day_name, pod="m", description="Test Slot", enabled=True
        )

    def test_free_v2(self):
        response = self.client.get("/api/v2/free")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsInstance(data, list)
        if data:
            self.assertNotIn("tutors", data[0])
            self.assertNotIn("is_registered", data[0])

    def test_special_dates_are_public_and_upcoming(self):
        tomorrow = self.today + datetime.timedelta(days=1)
        SpecialDate.objects.create(
            date=tomorrow, free_slots=-1, closed=True, announcement="Kerstvakantie"
        )
        SpecialDate.objects.create(
            date=self.today, pod="e", free_slots=12, closed=False
        )
        SpecialDate.objects.create(
            date=self.today - datetime.timedelta(days=1), free_slots=-1, closed=True
        )

        response = self.client.get("/api/v1/special_dates")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "special_dates": [
                    {
                        "date": self.today.isoformat(),
                        "pod": "e",
                        "closed": False,
                        "announcement": "",
                    },
                    {
                        "date": tomorrow.isoformat(),
                        "pod": None,
                        "closed": True,
                        "announcement": "Kerstvakantie",
                    },
                ]
            },
        )

    def test_special_dates_empty(self):
        response = self.client.get("/api/v1/special_dates")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"special_dates": []})

    def test_present_since_date(self):
        Presence.objects.create(
            user=self.user, date=self.today, pod=self.slot.pod, seen=True
        )
        path = f"/api/v1/present_since_date/{self.user.username}/{self.today.year}/{self.today.month}/{self.today.day}"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)

    def test_access_token_query_parameter_is_ignored(self):
        request = RequestFactory().get("/api/v1/slots?access_token=query-token")

        self.assertIsNone(get_access_token(request))

    def test_access_token_is_extracted_from_authorization_header(self):
        request = RequestFactory().get(
            "/api/v1/slots", HTTP_AUTHORIZATION="Bearer header-token"
        )

        self.assertEqual(get_access_token(request), "header-token")

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode")
    def test_api_with_auth_mixin(
        self, mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        # Test an API view that uses AuthenticatedMixin
        mock_get_token.return_value = "fake-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["HS512"],
            "issuer": "https://idp.example/",
        }
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "1",  # will become idp-1 which is self.user
            "email": "user@example.com",
            "given_name": "Test",
            "family_name": "User",
            "account_type": "lid",
            "days": 3,
            "stripcard": None,
        }

        # Test Slots API as superuser
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "2",  # will become idp-2 which is self.superuser
            "email": "admin@example.com",
            "given_name": "Admin",
            "family_name": "User",
            "account_type": "begeleider",
            "days": 7,
            "stripcard": None,
        }
        trusted_audiences = [settings.IDP_CLIENT_ID, "mobile-app-client-id"]
        with self.settings(IDP_TRUSTED_AUDIENCES=trusted_audiences):
            response = self.client.get("/api/v1/slots")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("slots", data)
        self.assertIn("members", data)
        mock_jwt_decode.assert_called_once()
        decode_kwargs = mock_jwt_decode.call_args.kwargs
        self.assertEqual(decode_kwargs["algorithms"], ["RS256"])
        self.assertEqual(decode_kwargs["audience"], trusted_audiences)
        self.assertEqual(decode_kwargs["issuer"], "https://idp.example/")
        self.assertNotIn("verify_aud", decode_kwargs["options"])

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode")
    def test_api_resets_stripcard_counters_when_claim_is_missing(
        self, mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "fake-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "1",
            "email": "user@example.com",
            "given_name": "Test",
            "family_name": "User",
            "account_type": "lid",
            "days": 3,
        }
        self.user_info.stripcard_used = 2
        self.user_info.stripcard_count = 5
        self.user_info.stripcard_expires = datetime.date(2029, 1, 1)
        self.user_info.save()

        response = self.client.get("/api/v1/slots")

        self.assertEqual(response.status_code, 200)
        self.user_info.refresh_from_db()
        self.assertEqual(self.user_info.stripcard_used, 0)
        self.assertEqual(self.user_info.stripcard_count, 0)
        self.assertEqual(self.user_info.stripcard_expires, datetime.date(2029, 1, 1))
        required_claims = mock_jwt_decode.call_args.kwargs["options"]["require"]
        self.assertNotIn("stripcard", required_claims)

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode")
    def test_api_saves_nested_stripcard_claim(
        self, mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "fake-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "1",
            "email": "user@example.com",
            "given_name": "Test",
            "family_name": "User",
            "account_type": "strippenkaart",
            "days": 3,
            "stripcard": {
                "count": 8,
                "used": 2,
                "expires": "2031-04-02",
            },
        }
        self.user_info.account_type = "strippenkaart"
        self.user_info.stripcard_count = 5
        self.user_info.stripcard_used = 1
        self.user_info.stripcard_expires = datetime.date(2029, 1, 1)
        self.user_info.save()

        response = self.client.get("/api/v1/slots")

        self.assertEqual(response.status_code, 200)
        self.user_info.refresh_from_db()
        self.assertEqual(self.user_info.stripcard_count, 8)
        self.assertEqual(self.user_info.stripcard_used, 2)
        self.assertEqual(self.user_info.stripcard_expires, datetime.date(2031, 4, 2))

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode", side_effect=jwt.InvalidTokenError("invalid token"))
    def test_invalid_jwt_returns_forbidden(
        self, _mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "invalid-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }

        with self.assertLogs("aanmelden.src.mixins", level="WARNING") as logs:
            response = self.client.get("/api/v1/slots")

        self.assertEqual(response.status_code, 403)
        self.assertIn("InvalidTokenError", logs.output[0])
        self.assertNotIn("invalid token", logs.output[0])

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch(
        "jwt.decode",
        side_effect=MissingRequiredClaimError("email"),
    )
    def test_missing_required_claim_is_logged_without_token(
        self, _mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "sensitive-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }

        with self.assertLogs("aanmelden.src.mixins", level="WARNING") as logs:
            response = self.client.get("/api/v1/slots")

        self.assertEqual(response.status_code, 403)
        self.assertIn("MissingRequiredClaimError", logs.output[0])
        self.assertIn("missing claim: email", logs.output[0])
        self.assertNotIn("sensitive-token", logs.output[0])

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode")
    def test_mark_seen_api(
        self, mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "fake-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "2",
            "email": "admin@example.com",
            "given_name": "Admin",
            "family_name": "User",
            "account_type": "begeleider",
            "days": 7,
            "stripcard": None,
        }
        presence = Presence.objects.create(
            user=self.user, date=self.today, pod=self.slot.pod
        )

        path = f"/api/v1/seen/{presence.pk}/true"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        presence.refresh_from_db()
        self.assertTrue(presence.seen)

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode")
    def test_register_manual_api(
        self, mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "fake-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "2",
            "email": "admin@example.com",
            "given_name": "Admin",
            "family_name": "User",
            "account_type": "begeleider",
            "days": 7,
            "stripcard": None,
        }

        path = (
            f"/api/v1/register_manual/{self.slot.name}/{self.slot.pod}/{self.user.pk}"
        )
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Presence.objects.filter(user=self.user, pod=self.slot.pod).exists()
        )

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode")
    def test_future_update_api(
        self, mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "fake-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "2",
            "email": "admin@example.com",
            "given_name": "Admin",
            "family_name": "User",
            "account_type": "begeleider",
            "days": 7,
            "stripcard": None,
        }

        tomorrow = self.today + datetime.timedelta(days=1)
        tomorrow_day_name = tomorrow.strftime("%a").lower()
        Slot.objects.create(
            name=tomorrow_day_name, pod="m", description="Tomorrow Slot", enabled=True
        )

        data = {"add": [tomorrow.isoformat()]}
        response = self.client.patch(
            "/api/v1/future", data=json.dumps(data), content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Presence.objects.filter(user=self.superuser, date=tomorrow).exists()
        )

        data = {"remove": [tomorrow.isoformat()]}
        response = self.client.patch(
            "/api/v1/future", data=json.dumps(data), content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            Presence.objects.filter(user=self.superuser, date=tomorrow).exists()
        )

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode")
    def test_register_api(
        self, mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "fake-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "1",
            "email": "user@example.com",
            "given_name": "Test",
            "family_name": "User",
            "account_type": "lid",
            "days": 3,
            "stripcard": None,
        }

        # Test Register API
        path = f"/api/v1/register/{self.slot.name}/{self.slot.pod}"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Presence.objects.filter(user=self.user, pod=self.slot.pod).exists()
        )

    @patch("aanmelden.src.mixins.get_access_token")
    @patch("aanmelden.src.mixins.get_openid_configuration")
    @patch("aanmelden.src.mixins.get_jwks_client")
    @patch("jwt.decode")
    def test_deregister_api(
        self, mock_jwt_decode, _mock_jwks, mock_openid, mock_get_token
    ):
        mock_get_token.return_value = "fake-token"
        mock_openid.return_value = {
            "id_token_signing_alg_values_supported": ["RS256"],
            "issuer": "https://idp.example/",
        }
        mock_jwt_decode.return_value = {
            "aanmelden": True,
            "sub": "1",
            "email": "user@example.com",
            "given_name": "Test",
            "family_name": "User",
            "account_type": "lid",
            "days": 3,
            "stripcard": None,
        }
        Presence.objects.create(user=self.user, date=self.today, pod=self.slot.pod)

        # Test DeRegister API
        path = f"/api/v1/deregister/{self.slot.name}/{self.slot.pod}"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            Presence.objects.filter(user=self.user, pod=self.slot.pod).exists()
        )

    def test_introspection_cache_entry_does_not_authorize_client(self):
        cache.clear()
        self.addCleanup(cache.clear)
        cache.set("introspection_token", {"access_token": "secret"}, timeout=1800)

        with patch(
            "aanmelden.src.mixins.ClientCredentialsRequiredMixin.validate_client_token",
            return_value=False,
        ) as validate_client_token:
            response = self.client.post(
                f"/api/v2/are_present/{self.slot.name}/{self.slot.pod}",
                HTTP_AUTHORIZATION="Bearer introspection_token",
            )

        self.assertEqual(response.status_code, 403)
        validate_client_token.assert_called_once()

    def test_truthy_client_token_cache_value_does_not_authorize(self):
        cache.clear()
        self.addCleanup(cache.clear)
        token = "cached-token"
        token_cache_key = (
            "client_token:" + hashlib.sha256(token.encode("utf-8")).hexdigest()
        )
        cache.set(token_cache_key, {"valid": True}, timeout=1800)

        response = self.client.post(
            f"/api/v2/are_present/{self.slot.name}/{self.slot.pod}",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )

        self.assertEqual(response.status_code, 403)
