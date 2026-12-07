from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_enforce_email_whitespace")]
    operations = [
        migrations.AddField(
            model_name="user",
            name="session_version",
            field=models.PositiveBigIntegerField(default=0, editable=False),
        ),
        migrations.RunSQL(
            """
            CREATE FUNCTION accounts_revoke_sessions() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                NEW.session_version := OLD.session_version;
                IF OLD.is_active AND NOT NEW.is_active THEN
                    NEW.session_version := OLD.session_version + 1;
                END IF;
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER accounts_revoke_sessions
            BEFORE UPDATE OF is_active, session_version ON accounts_user
            FOR EACH ROW EXECUTE FUNCTION accounts_revoke_sessions();
            """,
            """
            DROP TRIGGER accounts_revoke_sessions ON accounts_user;
            DROP FUNCTION accounts_revoke_sessions();
            """,
        ),
    ]
