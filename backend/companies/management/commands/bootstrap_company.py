from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from companies.services import CompanyError, bootstrap


class Command(BaseCommand):
    help = "Create a new company with an existing active account as its first Owner."

    def add_arguments(self, parser):
        parser.add_argument("--id", type=UUID, required=True)
        for field in ("name", "owner-email", "operator"):
            parser.add_argument("--" + field, required=True)

    def handle(self, **options):
        try:
            company = bootstrap(
                options["id"],
                options["name"],
                options["owner_email"],
                options["operator"],
            )
        except CompanyError as exc:
            raise CommandError(exc.code) from exc
        return str(company.pk)
