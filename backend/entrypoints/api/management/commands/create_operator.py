"""Provision the named Django accounts used at the incident review gate."""
import re
import warnings
from getpass import GetPassWarning, getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction


class Command(BaseCommand):
    help = "Create a named SRE, platform engineer, service owner or merchant reader."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--role", choices=("sre", "platform", "owner", "merchant"), required=True)
        parser.add_argument("--service", help="Service name for an owner or merchant reader, e.g. payments-api.")
        parser.add_argument("--merchant", help="Exact merchant ID for the merchant reader, e.g. M-1007.")

    def handle(self, *args, username, role, service, merchant, **options):
        if role in ("owner", "merchant"):
            if not service or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", service):
                raise CommandError("Supply --service with a valid DNS label, e.g. payments-api.")
        elif service is not None:
            raise CommandError("Use --service only with --role owner or merchant.")
        if role == "merchant":
            if not merchant or not re.fullmatch(r"[\w.-]{1,64}", merchant, re.ASCII):
                raise CommandError("Supply --merchant with an exact merchant identifier, e.g. M-1007.")
            group_name = f"merchant:{service}:{merchant}"
        elif merchant is not None:
            raise CommandError("Use --merchant only with --role merchant.")
        else:
            group_name = f"owner:{service}" if role == "owner" else role

        users = get_user_model().objects
        user = users.model(username=username)
        try:
            user.full_clean(exclude=["password"], validate_unique=False)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        if users.filter(username=user.username).exists():
            raise CommandError("This username already exists.")

        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                password = getpass("Password: ")
                confirmation = getpass("Confirm password: ")
        except (EOFError, KeyboardInterrupt, GetPassWarning) as error:
            raise CommandError("Password entry requires an interactive terminal.") from error
        if not password.strip() or password != confirmation:
            raise CommandError("Enter the same nonblank password twice.")
        try:
            validate_password(password, user=user)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        user.set_password(password)
        try:
            with transaction.atomic():
                user.save(force_insert=True)
                group, _ = Group.objects.get_or_create(name=group_name)
                user.groups.add(group)
        except IntegrityError as error:
            if users.filter(username=user.username).exists():
                raise CommandError("This username already exists.") from error
            raise
        self.stdout.write(self.style.SUCCESS(f"Created {user.get_username()} in {group_name}."))
