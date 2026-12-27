import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse

from aanmelden.src.models import Slot, SpecialDate, UserInfo, Presence

DjoUser = get_user_model()


class ViewsTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        # Create a normal user
        self.user = DjoUser.objects.create_user(
            username="idp-1", email="user@example.com"
        )
        self.user_info = UserInfo.objects.create(
            user=self.user, days=3, account_type="lid"
        )

        # Create a superuser (begeleider)
        self.superuser = DjoUser.objects.create_superuser(
            username="idp-2", email="admin@example.com"
        )
        self.superuser_info = UserInfo.objects.create(
            user=self.superuser, days=7, account_type="begeleider"
        )

        # Create a slot for today
        today = datetime.date.today()
        # DAY_CHOICES = (('mon', 'Maandag'), ...)
        day_name = today.strftime("%a").lower()
        self.slot = Slot.objects.create(
            name=day_name, pod="m", description="Test Slot", enabled=True  # Ochtend
        )

    def test_logout_button_posts_to_local_logout_view(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("main"))

        self.assertContains(response, f'action="{reverse("logoff")}"')
        self.assertContains(response, 'method="post"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_logout_ends_django_session_and_redirects_to_logged_out_page(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse("logoff"))

        self.assertRedirects(
            response, reverse("logged_out"), fetch_redirect_response=False
        )
        self.assertNotIn("_auth_user_id", self.client.session)

        response = self.client.get(reverse("logged_out"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "logout.html")
        self.assertContains(response, "Je bent uitgelogd.")

    def test_oauth_callback_rejects_missing_saved_state(self):
        session = self.client.session
        session["code_verifier"] = "saved-verifier"
        session.save()

        with patch("aanmelden.src.views.OAuth2Session") as oauth_session:
            response = self.client.get("/oauth/callback?code=code&state=state")

        self.assertEqual(response.status_code, 403)
        oauth_session.assert_not_called()

    def test_oauth_callback_rejects_missing_code_verifier(self):
        session = self.client.session
        session["oauth_state"] = "saved-state"
        session.save()

        with patch("aanmelden.src.views.OAuth2Session") as oauth_session:
            response = self.client.get("/oauth/callback?code=code&state=state")

        self.assertEqual(response.status_code, 403)
        oauth_session.assert_not_called()

    def test_main_view_requires_login(self):
        response = self.client.get(reverse("main"))
        self.assertEqual(response.status_code, 302)
        # Login URL usually has a next parameter
        self.assertIn(reverse("login"), response.url)

    def test_main_view_authenticated(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("main"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "main.html")
        self.assertIn("slots", response.context)

    def test_register_view(self):
        self.client.force_login(self.user)
        # Match URL pattern: register/day/<str:day>/<str:pod>
        response = self.client.get(
            reverse("register", kwargs={"day": self.slot.name, "pod": self.slot.pod})
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registered.html")
        self.assertTrue(
            Presence.objects.filter(user=self.user, pod=self.slot.pod).exists()
        )

    def test_register_disabled_slot(self):
        self.client.force_login(self.user)
        self.slot.enabled = False
        self.slot.save()

        response = self.client.get(
            reverse("register", kwargs={"day": self.slot.name, "pod": self.slot.pod})
        )

        self.assertRedirects(
            response,
            reverse("full", kwargs={"day": self.slot.name, "pod": self.slot.pod}),
        )
        self.assertFalse(Presence.objects.filter(user=self.user).exists())

    def test_register_closed_special_date_with_negative_free_slots(self):
        self.client.force_login(self.user)
        SpecialDate.objects.create(
            date=self.slot.date, pod=self.slot.pod, free_slots=-1, closed=True
        )

        response = self.client.get(
            reverse("register", kwargs={"day": self.slot.name, "pod": self.slot.pod})
        )

        self.assertRedirects(
            response,
            reverse("full", kwargs={"day": self.slot.name, "pod": self.slot.pod}),
        )
        self.assertFalse(Presence.objects.filter(user=self.user).exists())

    def test_register_rejects_expired_stripcard(self):
        self.client.force_login(self.user)
        self.user_info.account_type = "strippenkaart"
        self.user_info.stripcard_count = 5
        self.user_info.stripcard_expires = self.slot.date - datetime.timedelta(days=1)
        self.user_info.save()

        response = self.client.get(
            reverse("register", kwargs={"day": self.slot.name, "pod": self.slot.pod})
        )

        self.assertRedirects(response, reverse("stripcard_full"))
        self.assertFalse(Presence.objects.filter(user=self.user).exists())

    def test_register_accepts_stripcard_on_its_expiration_date(self):
        self.client.force_login(self.user)
        self.user_info.account_type = "strippenkaart"
        self.user_info.stripcard_count = 5
        self.user_info.stripcard_expires = self.slot.date
        self.user_info.save()

        response = self.client.get(
            reverse("register", kwargs={"day": self.slot.name, "pod": self.slot.pod})
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(Presence.objects.filter(user=self.user).exists())

    def test_deregister_view(self):
        self.client.force_login(self.user)
        # First register
        Presence.objects.create(
            user=self.user, date=datetime.date.today(), pod=self.slot.pod
        )

        response = self.client.get(
            reverse("deregister", kwargs={"day": self.slot.name, "pod": self.slot.pod})
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "deregistered.html")
        self.assertFalse(
            Presence.objects.filter(user=self.user, pod=self.slot.pod).exists()
        )

    def test_report_view_requires_begeleider(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("report"))
        self.assertEqual(
            response.status_code, 403
        )  # BegeleiderRequiredMixin returns Forbidden

    def test_report_view_begeleider(self):
        self.client.force_login(self.superuser)
        response = self.client.get(reverse("report"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "report.html")

    def test_calendar_view_begeleider(self):
        self.client.force_login(self.superuser)
        response = self.client.get(reverse("calendar"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "calendar.html")

    def test_mark_as_seen(self):
        self.client.force_login(self.superuser)
        presence = Presence.objects.create(
            user=self.user, date=datetime.date.today(), pod=self.slot.pod
        )

        # seen/int:pk/str:seen
        response = self.client.get(
            reverse("seen", kwargs={"pk": presence.pk, "seen": "true"})
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        presence.refresh_from_db()
        self.assertTrue(presence.seen)

    def test_register_manual(self):
        self.client.force_login(self.superuser)
        # register-manual/<str:day>/<str:pod>
        # This is a CreateView for Presence, but it has custom post logic
        response = self.client.post(
            reverse(
                "register-manual", kwargs={"day": self.slot.name, "pod": self.slot.pod}
            ),
            {"user": self.user.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Presence.objects.filter(user=self.user, pod=self.slot.pod).exists()
        )
