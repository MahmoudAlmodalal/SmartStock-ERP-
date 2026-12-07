"use client";

import { useEffect, useState, type FormEvent } from "react";
import { AuthError, request, write } from "./auth-api";

const words = {
  de: {
    companies: "Unternehmen", empty: "Kein Unternehmen verfügbar. Bitte wenden Sie sich an Ihre Administration.",
    name: "Unternehmensname", save: "Speichern", members: "Mitgliedschaften", email: "E-Mail",
    role: "Rolle", add: "Mitglied hinzufügen", change: "Rolle ändern", off: "Deaktivieren", on: "Reaktivieren",
    active: "Aktiv", inactive: "Inaktiv", confirm: "Änderung bestätigen?", loading: "Bitte warten …",
    unavailable: "Der Dienst ist gerade nicht erreichbar.", permission_denied: "Zugriff verweigert.",
    csrf_failed: "Sicherheitsprüfung fehlgeschlagen. Bitte erneut versuchen.", retry: "Erneut versuchen",
    validation_error: "Bitte überprüfen Sie Ihre Eingaben.", account_unavailable: "Kein verfügbares Konto mit dieser E-Mail-Adresse.",
    duplicate_membership: "Diese Mitgliedschaft besteht bereits.", last_owner_required: "Ein aktiver Inhaber muss verbleiben.",
    membership_not_found: "Mitgliedschaft nicht gefunden.", owner: "Inhaber", admin: "Administrator",
    warehouse_employee: "Lagermitarbeiter", viewer: "Leseberechtigter",
  },
  en: {
    companies: "Companies", empty: "No companies available. Please contact your administrator.",
    name: "Company name", save: "Save", members: "Memberships", email: "Email",
    role: "Role", add: "Add member", change: "Change role", off: "Deactivate", on: "Reactivate",
    active: "Active", inactive: "Inactive", confirm: "Confirm this change?", loading: "Please wait …",
    unavailable: "The service is currently unavailable.", permission_denied: "Access denied.",
    csrf_failed: "Security check failed. Please try again.", retry: "Try again",
    validation_error: "Please check your entries.", account_unavailable: "No available account with this email address.",
    duplicate_membership: "This membership already exists.", last_owner_required: "One active owner must remain.",
    membership_not_found: "Membership not found.", owner: "Owner", admin: "Admin",
    warehouse_employee: "Warehouse Employee", viewer: "Viewer",
  },
};
const roles = ["owner", "admin", "warehouse_employee", "viewer"] as const;
type Role = typeof roles[number];
type Summary = { id: string; name: string; role: Role };
type Member = { id: number; email: string; role: Role; is_active: boolean };
type Data = { choices: Summary[]; company?: Summary & { capabilities: string[] }; members: Member[] };

function handleFailure(e: unknown, suffix: string) {
  const code = e instanceof AuthError ? e.code : "unavailable";
  if (code === "authentication_required") location.replace("/login" + suffix);
  if (code === "permission_denied") location.replace("/app" + suffix + "&denied=1");
  return code;
}

export default function Companies({ companyId, language }: { companyId?: string; language: "de" | "en" }) {
  const t = words[language];
  const suffix = "?lang=" + language;
  const base = "companies/" + encodeURIComponent(companyId ?? "");
  const [data, setData] = useState<Data>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    async function load() {
      try {
        const { companies: choices } = await (await request("companies", options)).json();
        const company = companyId ? await (await request(base, options)).json() : undefined;
        const members = company?.capabilities.includes("memberships.view")
          ? (await (await request(base + "/memberships", options)).json()).memberships : [];
        if (!controller.signal.aborted) {
          setData({ choices, company, members });
          if (!companyId && new URLSearchParams(location.search).has("denied")) setError("permission_denied");
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(handleFailure(e, suffix));
      }
    }
    void load();
    return () => controller.abort();
  }, [companyId, base, suffix]);

  async function submit(event: FormEvent<HTMLFormElement>, path: string, method = "POST") {
    event.preventDefault();
    if (busy) return;
    if (!event.currentTarget.checkValidity()) {
      setError("validation_error");
      event.currentTarget.querySelector<HTMLElement>(":invalid")?.focus();
      return;
    }
    if (!window.confirm(t.confirm)) return;
    setBusy(true);
    try {
      await write(base + path, JSON.stringify(Object.fromEntries(new FormData(event.currentTarget))), method);
      location.reload();
    } catch (e) {
      if (e instanceof AuthError && ["permission_denied", "authentication_required"].includes(e.code)) setData(undefined);
      setError(handleFailure(e, suffix));
      setBusy(false);
    }
  }
  const { company, choices, members } = data ?? {};
  const can = (cap: string) => company?.capabilities.includes(cap);
  const roleSelect = (role: Role) => <label>{t.role}<select name="role" defaultValue={role}>
    {roles.filter(r => r !== "owner" || can("memberships.manage_owners")).map(r => <option key={r} value={r}>{t[r]}</option>)}
  </select></label>;
  return <section>
    {error && <p role="alert">{t[error as keyof typeof t] ?? t.unavailable}</p>}
    {!data && (error ? <button onClick={() => location.reload()}>{t.retry}</button> : <p role="status">{t.loading}</p>)}
    {choices && <><h2>{t.companies}</h2>{choices.length ? <ul>{choices.map(c => <li key={c.id}>
      <a href={"/app/companies/" + c.id + suffix} aria-current={c.id === companyId ? "page" : undefined}>{c.name}</a> · {t[c.role]}
    </li>)}</ul> : <p>{t.empty}</p>}</>}
    {company && <><h2>{company.name}</h2><p>{t.role} · {t[company.role]}</p>
      {can("company.update") && <form noValidate onSubmit={e => submit(e, "", "PATCH")}>
        <label>{t.name}<input name="name" defaultValue={company.name} maxLength={200} required /></label>
        <button disabled={busy}>{t.save}</button></form>}
      {can("memberships.view") && <><h3>{t.members}</h3>
        {can("memberships.manage") && <form noValidate onSubmit={e => submit(e, "/memberships")}>
          <label>{t.email}<input name="email" type="text" inputMode="email" required /></label>{roleSelect("viewer")}
          <button disabled={busy}>{t.add}</button></form>}
        {members?.map(m => <article key={m.id}><h4>{m.email}</h4><p>{t[m.role]} · {m.is_active ? t.active : t.inactive}</p>
          {can("memberships.manage") && (m.role !== "owner" || can("memberships.manage_owners")) && <>
            <form noValidate onSubmit={e => submit(e, "/memberships/" + m.id + "/change-role")}>{roleSelect(m.role)}
              <button disabled={busy}>{t.change}</button></form>
            <form noValidate onSubmit={e => submit(e, "/memberships/" + m.id + (m.is_active ? "/deactivate" : "/reactivate"))}>
              <button disabled={busy}>{m.is_active ? t.off : t.on}</button></form></>}
        </article>)}</>}
    </>}
  </section>;
}
