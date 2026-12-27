import { createApp, nextTick } from "vue";
import { expect, it, vi } from "vitest";
import Members from "./Members.vue";
import { api, ApiError } from "./api";

const flush = async () => {
  for (let i = 0; i < 16; i++) await Promise.resolve();
  await nextTick();
};

it("preserves a profile draft while refreshing revoked invitations", async () => {
  vi.spyOn(api, "members").mockResolvedValue({
    members: [{ user: "admin", name: "Admin", role: "Administrator", active: true, enabled: true, can_receive: false }], total: 1,
  });
  vi.spyOn(api, "invitations")
    .mockResolvedValueOnce({ invitations: [{ invitation_id: "invite", email: "fixture@example.invalid", role: "Viewer", can_receive: false, expires_at: "2027-01-01 00:00:00" }] })
    .mockResolvedValue({ invitations: [] });
  vi.spyOn(api, "revokeInvitation").mockResolvedValue({ invitation_id: "invite", status: "revoked" });
  const company = { company_id: "A", name: "Fixture", legal_name: "Old Company", contact_email: "", address: "",
    notify_dispatch: false, max_line_quantity: 0, profile_revision: "a".repeat(64) };
  const profile = vi.spyOn(api, "profile").mockResolvedValue(company);
  const save = vi.spyOn(api, "saveProfile").mockResolvedValue({ ...company, legal_name: "New Company", max_line_quantity: 25 });
  const saveNotifications = vi.spyOn(api, "setNotifications").mockResolvedValue({ notify_dispatch: false });
  const saveLimit = vi.spyOn(api, "setOrderLimit").mockResolvedValue({ max_line_quantity: 25 });
  const root = document.createElement("div");
  const app = createApp(Members, { companyId: "A", selfLogin: "admin", canManageOwners: false, canEditProfile: true });
  try {
    app.mount(root);
    await flush();
    const input = root.querySelector<HTMLInputElement>('[data-test="profile-legal-name"]')!;
    input.value = "New Company";
    input.dispatchEvent(new Event("input"));
    root.querySelector<HTMLButtonElement>('[data-test="revoke"]')!.click();
    await flush();
    expect(root.querySelector('[data-test="invitation"]')).toBeNull();
    expect(input.value).toBe("New Company");
    expect(profile).toHaveBeenCalledTimes(1);
    const limit = root.querySelector<HTMLInputElement>('[data-test="profile-order-limit"]')!;
    const setLimit = (raw: string) => { limit.value = raw; limit.dispatchEvent(new Event("input")); };
    const submit = () => root.querySelector('[data-test="profile"]')!.dispatchEvent(new Event("submit", { cancelable: true }));
    for (const invalid of ["٢٫٥", "", "١٠٠٠٠١", "-١"]) {
      setLimit(invalid);
      await flush();
      expect(root.querySelector<HTMLButtonElement>('[data-test="profile-save"]')!.disabled).toBe(true);
      submit();
      expect(save).not.toHaveBeenCalled();
      expect(saveNotifications).not.toHaveBeenCalled();
      expect(saveLimit).not.toHaveBeenCalled();
    }
    setLimit("۲٥");
    submit();
    await flush();
    expect(saveLimit).not.toHaveBeenCalled();
    expect(saveNotifications).not.toHaveBeenCalled();
    expect(save).toHaveBeenCalledExactlyOnceWith({ company_id: "A", legal_name: "New Company", contact_email: "", address: "",
      notify_dispatch: false, max_line_quantity: 25, expected_revision: company.profile_revision });
    expect(limit.value).toBe("25");
    expect(root.querySelector('[data-test="profile-saved"]')).not.toBeNull();
  } finally {
    app.unmount();
    vi.restoreAllMocks();
  }
});

it("requires a fresh directory before editing again and reloads without repeating a saved change", async () => {
  const member = { user: "fixture-user", name: "Fixture", role: "Warehouse Employee", active: true, enabled: true, can_receive: true };
  const read = vi.spyOn(api, "members").mockResolvedValueOnce({ members: [member], total: 1 })
    .mockRejectedValueOnce(new ApiError("server", 503, "Read interrupted"))
    .mockResolvedValueOnce({ members: [{ ...member, active: false }], total: 1 });
  vi.spyOn(api, "invitations").mockResolvedValue({ invitations: [] });
  const change = vi.spyOn(api, "updateMember").mockResolvedValue({ ...member, active: false });
  const invite = vi.spyOn(api, "invite");
  const root = document.createElement("div");
  const app = createApp(Members, { companyId: "company", selfLogin: "fixture-admin", canManageOwners: false, canEditProfile: false });
  try {
    app.mount(root);
    await flush();
    const toggle = root.querySelector<HTMLButtonElement>('[data-test="toggle-active"]')!;
    const initial = toggle.textContent;
    toggle.click();
    await flush();
    expect(toggle.disabled).toBe(true);
    expect(toggle.textContent).toBe(initial);
    expect(root.querySelector<HTMLButtonElement>('[data-test="invite-send"]')?.disabled).toBe(true);
    toggle.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    root.querySelector('[data-test="invite-email"]')?.closest("form")?.dispatchEvent(new Event("submit", { cancelable: true }));
    expect(change).toHaveBeenCalledTimes(1);
    expect(invite).not.toHaveBeenCalled();
    root.querySelector<HTMLButtonElement>('[data-test="members-directory-retry"] button')!.click();
    await flush();
    expect(toggle.disabled).toBe(false);
    expect(toggle.textContent).not.toBe(initial);
    expect(root.querySelector('[data-test="members-directory-retry"]')).toBeNull();
    expect(change).toHaveBeenCalledExactlyOnceWith({ company_id: "company", user: "fixture-user", active: 0 });
    expect(read.mock.calls).toEqual([["company"], ["company"], ["company"]]);
  } finally {
    app.unmount();
    vi.restoreAllMocks();
  }
});

it.each([
  ["server", 503, true],
  ["unknown", 503, true],
  ["permission_denied", 403, false],
] as const)("keeps company settings hidden on %s (%s), retryable: %s", async (code, status, retryable) => {
  vi.spyOn(api, "members").mockResolvedValue({
    members: [{ user: "admin", name: "Admin", role: "Administrator", active: true, enabled: true, can_receive: false }], total: 1,
  });
  vi.spyOn(api, "invitations").mockResolvedValue({ invitations: [] });
  const profile = { company_id: "A", name: "Fixture", legal_name: "Recorded company", contact_email: "shop@example.invalid",
    address: "", notify_dispatch: true, max_line_quantity: 42, profile_revision: "b".repeat(64) };
  const read = vi.spyOn(api, "profile").mockRejectedValueOnce(new ApiError(code, status, "Could not read settings")).mockResolvedValueOnce(profile);
  const save = vi.spyOn(api, "saveProfile");
  const root = document.createElement("div");
  const app = createApp(Members, { companyId: "A", selfLogin: "admin", canManageOwners: false, canEditProfile: true });
  try {
    app.mount(root);
    await flush();
    expect(root.querySelector('[data-test="profile"]')).toBeNull();
    expect(root.querySelector('[data-test="member"]')).not.toBeNull();
    const retry = root.querySelector<HTMLButtonElement>('[data-test="profile-read-retry"]');
    expect(!!retry).toBe(retryable);
    if (!retryable) {
      expect(read.mock.calls).toEqual([["A"]]);
      expect(save).not.toHaveBeenCalled();
      return;
    }
    retry!.click();
    await flush();
    expect(read.mock.calls).toEqual([["A"], ["A"]]);
    expect(save).not.toHaveBeenCalled();
    expect(root.querySelector('[data-test="profile-read-gate"]')).toBeNull();
    expect(root.querySelector<HTMLInputElement>('[data-test="profile-legal-name"]')?.value).toBe(profile.legal_name);
    expect(root.querySelector<HTMLInputElement>('[data-test="profile-notify-dispatch"]')?.checked).toBe(true);
    expect(root.querySelector<HTMLInputElement>('[data-test="profile-order-limit"]')?.value).toBe("42");
  } finally {
    app.unmount();
    vi.restoreAllMocks();
  }
});

it.each([
  ["network", 0, true],
  ["network", 0, false],
  ["unknown", 503, true],
  ["unknown", 503, false],
] as const)("checks saved settings by reading after %s (%s), match %s", async (code, status, matches) => {
  vi.spyOn(api, "members").mockResolvedValue({
    members: [{ user: "admin", name: "Admin", role: "Administrator", active: true, enabled: true, can_receive: false }], total: 1,
  });
  vi.spyOn(api, "invitations").mockResolvedValue({ invitations: [] });
  const profile = { company_id: "A", name: "Fixture", legal_name: "Before", contact_email: "shop@example.invalid",
    address: "", notify_dispatch: true, max_line_quantity: 42, profile_revision: "b".repeat(64) };
  const read = vi.spyOn(api, "profile").mockResolvedValueOnce(profile)
    .mockRejectedValueOnce(new ApiError("server", 503, "Read temporarily unavailable"))
    .mockResolvedValueOnce(matches ? { ...profile, legal_name: "After", profile_revision: "c".repeat(64) } : profile);
  const save = vi.spyOn(api, "saveProfile").mockRejectedValueOnce(new ApiError(code, status, "Reply unavailable"));
  const root = document.createElement("div");
  const app = createApp(Members, { companyId: "A", selfLogin: "admin", canManageOwners: false, canEditProfile: true });
  try {
    app.mount(root);
    await flush();
    const name = root.querySelector<HTMLInputElement>('[data-test="profile-legal-name"]')!;
    name.value = " After ";
    name.dispatchEvent(new Event("input"));
    const submit = () => root.querySelector('[data-test="profile"]')!.dispatchEvent(new Event("submit", { cancelable: true }));
    submit();
    await flush();
    expect(root.querySelector('[data-test="profile-save-pending"]')).not.toBeNull();
    expect(root.querySelector<HTMLFieldSetElement>('[data-test="profile"] fieldset')!.disabled).toBe(true);
    const check = root.querySelector<HTMLButtonElement>('[data-test="profile-check-save"]')!;
    submit();
    check.click();
    await flush();
    expect(root.querySelector('[data-test="profile-save-pending"]')).not.toBeNull();
    check.click();
    await flush();
    expect(read.mock.calls).toEqual([["A"], ["A"], ["A"]]);
    expect(save).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-test="profile-save-pending"]')).toBeNull();
    expect(root.querySelector('[data-test="profile-save-readback"]')).not.toBeNull();
    expect(name.value).toBe(matches ? "After" : " After ");
  } finally {
    app.unmount();
    vi.restoreAllMocks();
  }
});

it("keeps edits on a stale profile conflict and reloads only after a deliberate choice", async () => {
  vi.spyOn(api, "members").mockResolvedValue({
    members: [{ user: "admin", name: "Admin", role: "Administrator", active: true, enabled: true, can_receive: false }], total: 1,
  });
  vi.spyOn(api, "invitations").mockResolvedValue({ invitations: [] });
  const before = { company_id: "A", name: "Fixture", legal_name: "Before", contact_email: "", address: "",
    notify_dispatch: true, max_line_quantity: 42, profile_revision: "0".repeat(64) };
  const newest = { ...before, legal_name: "Other tab", profile_revision: "1".repeat(64) };
  const read = vi.spyOn(api, "profile").mockResolvedValueOnce(before).mockResolvedValueOnce(newest);
  const save = vi.spyOn(api, "saveProfile").mockRejectedValueOnce(new ApiError("stale_company_profile", 409, "Changed"))
    .mockResolvedValueOnce({ ...newest, legal_name: "Reviewed", profile_revision: "2".repeat(64) });
  const root = document.createElement("div");
  const app = createApp(Members, { companyId: "A", selfLogin: "admin", canManageOwners: false, canEditProfile: true });
  try {
    app.mount(root);
    await flush();
    const name = root.querySelector<HTMLInputElement>('[data-test="profile-legal-name"]')!;
    const edit = (value: string) => { name.value = value; name.dispatchEvent(new Event("input")); };
    const submit = () => root.querySelector('[data-test="profile"]')!.dispatchEvent(new Event("submit", { cancelable: true }));
    edit("My draft");
    submit();
    await flush();
    expect(root.querySelector('[data-test="profile-stale"]')).not.toBeNull();
    expect(name.value).toBe("My draft");
    submit();
    expect(read).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledTimes(1);
    expect(save.mock.calls[0][0].expected_revision).toBe(before.profile_revision);
    root.querySelector<HTMLButtonElement>('[data-test="profile-load-current"]')!.click();
    await flush();
    expect(name.value).toBe("Other tab");
    expect(read).toHaveBeenCalledTimes(2);
    expect(save).toHaveBeenCalledTimes(1);
    edit("Reviewed");
    submit();
    await flush();
    expect(save.mock.calls[1][0].expected_revision).toBe(newest.profile_revision);
  } finally {
    app.unmount();
    vi.restoreAllMocks();
  }
});
