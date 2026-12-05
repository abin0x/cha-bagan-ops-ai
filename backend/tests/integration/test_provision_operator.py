from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError


pytestmark = [pytest.mark.db, pytest.mark.django_db]
PASSWORD_PROMPT = "entrypoints.api.management.commands.create_operator.getpass"


@pytest.mark.parametrize(("args", "group"), [
    (["--role", "owner", "--service", "payments-api"], "owner:payments-api"),
    (["--role", "merchant", "--service", "payments-api", "--merchant", "M-1007"], "merchant:payments-api:M-1007"),
    (["--role", "sre"], "sre"),
    (["--role", "platform"], "platform"),
])
def test_create_named_operator(args, group):
    with patch(PASSWORD_PROMPT, side_effect=["sample-credential"] * 2):
        call_command("create_operator", "alice", *args)
    user = get_user_model().objects.get(username="alice")
    assert user.check_password("sample-credential")
    assert list(user.groups.values_list("name", flat=True)) == [group]
    assert not user.is_staff and not user.is_superuser

    with patch(PASSWORD_PROMPT) as prompt, pytest.raises(CommandError, match="already exists"):
        call_command("create_operator", "alice", "--role", "sre")
    prompt.assert_not_called()
    user.refresh_from_db()
    assert user.check_password("sample-credential")
    assert list(user.groups.values_list("name", flat=True)) == [group]


@pytest.mark.parametrize("args", [
    ["--role", "owner"], ["--role", "sre", "--service", "payments-api"],
    ["--role", "platform", "--service", "payments-api"],
    ["--role", "owner", "--service", "*"],
    ["--role", "merchant", "--service", "payments-api"],
    ["--role", "merchant", "--service", "payments-api", "--merchant", "*"],
    ["--role", "owner", "--service", "payments-api", "--merchant", "M-1007"],
])
def test_invalid_scope_rejected_before_password(args):
    with patch(PASSWORD_PROMPT) as prompt, pytest.raises(CommandError):
        call_command("create_operator", "alice", *args)
    prompt.assert_not_called()
    assert not get_user_model().objects.exists()


def test_password_confirmation_failure_is_atomic():
    with patch(PASSWORD_PROMPT, side_effect=["first", "second"]), pytest.raises(CommandError):
        call_command("create_operator", "alice", "--role", "sre")
    assert not get_user_model().objects.exists()
