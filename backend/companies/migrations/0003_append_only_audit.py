from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("companies", "0002_guards")]
    operations = [
        migrations.RunSQL(
            """
            CREATE FUNCTION companies_guard_audit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'Company audit events are append-only' USING ERRCODE='23514';
            END $$;
            CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON companies_auditevent
            FOR EACH ROW EXECUTE FUNCTION companies_guard_audit();
            """,
            """
            DROP TRIGGER audit_append_only ON companies_auditevent;
            DROP FUNCTION companies_guard_audit();
            """,
        ),
    ]
