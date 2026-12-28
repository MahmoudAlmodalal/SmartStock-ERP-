"""Exercise the post-commit handoff through a synthetic Frappe transaction."""
import importlib
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import pytest


@pytest.fixture
def outbox():
    utils = ModuleType("frappe.utils")
    utils.add_to_date = utils.now_datetime = Mock()
    with patch.dict(sys.modules, {"frappe.utils": utils}):
        notifications = importlib.import_module("smartstock.notifications")
        site = Mock(conf={"smartstock_immediate_dispatch": True, "smartstock_notification_channel": "test"})
        site.db.get_value.return_value = SimpleNamespace(notify_dispatch=True, contact_email="ops@example.test")
        site.db.exists.side_effect = [False, True]
        with patch.object(notifications, "frappe", site):
            yield notifications, site


def test_enqueue_once_after_commit_without_recipient_or_body(outbox):
    service, site = outbox
    order = SimpleNamespace(name="ORDER", portal_reference="SO-1")
    service.queue_dispatched("A", order)
    service.queue_dispatched("A", order)
    site.enqueue.assert_called_once_with("smartstock.notifications.deliver", key="A:order_dispatched:ORDER",
                                        enqueue_after_commit=True, queue="short")
    site.db.commit.assert_not_called()


@pytest.mark.parametrize("config", [
    {"smartstock_migration_target": True}, {"smartstock_immediate_dispatch": "yes"},
    {"smartstock_notification_channel": None},
])
def test_outbox_keeps_pending_work_on_disabled_sites(outbox, config):
    service, site = outbox
    site.conf.update(config)
    service.queue_dispatched("A", SimpleNamespace(name="ORDER", portal_reference="SO-1"))
    site.enqueue.assert_not_called()
    site.get_doc.return_value.insert.assert_called_once()
