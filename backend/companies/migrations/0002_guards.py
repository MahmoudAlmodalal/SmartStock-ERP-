from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("companies", "0001_initial")]
    operations = [
        migrations.RunSQL(
            """
        CREATE FUNCTION companies_guard_identity() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Immutable membership identity' USING ERRCODE='23514';
        END $$;
        CREATE TRIGGER membership_identity BEFORE UPDATE ON companies_companymembership
        FOR EACH ROW WHEN (OLD.company_id <> NEW.company_id OR OLD.user_id <> NEW.user_id)
        EXECUTE FUNCTION companies_guard_identity();

        CREATE FUNCTION companies_guard_owner_account() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (SELECT FROM companies_companymembership
                       WHERE user_id=OLD.id AND is_active AND role='owner') THEN
                RAISE EXCEPTION 'Reassign active owner memberships first' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER owner_account_active BEFORE UPDATE OF is_active ON accounts_user
        FOR EACH ROW WHEN (OLD.is_active AND NOT NEW.is_active)
        EXECUTE FUNCTION companies_guard_owner_account();
    """,
            """
        DROP TRIGGER owner_account_active ON accounts_user;
        DROP FUNCTION companies_guard_owner_account();
        DROP TRIGGER membership_identity ON companies_companymembership;
        DROP FUNCTION companies_guard_identity();
    """,
        )
    ]
