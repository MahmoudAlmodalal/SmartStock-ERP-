"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { AuthError, session, type User } from "./auth-api";

import Companies from "./companies";

const messages = {
  de: {
    login: "Anmelden", logout: "Abmelden", account: "Mein Konto", email: "E-Mail",
    password: "Passwort", loading: "Bitte warten …", retry: "Erneut versuchen",
    authentication_required: "Bitte melden Sie sich an.", invalid_credentials: "E-Mail oder Passwort ist falsch.",
    permission_denied: "Zugriff verweigert.", csrf_failed: "Die Sicherheitsprüfung ist fehlgeschlagen. Bitte erneut versuchen.",
    rate_limited: "Zu viele Versuche. Bitte warten Sie eine Minute.",
    validation_error: "Bitte überprüfen Sie Ihre Eingaben.", unavailable: "Der Dienst ist gerade nicht erreichbar.",
    invalidEmail: "Geben Sie eine gültige E-Mail-Adresse ein.", invalidPassword: "Geben Sie ein gültiges Passwort ein.",
  },
  en: {
    login: "Sign in", logout: "Sign out", account: "My account", email: "Email",
    password: "Password", loading: "Please wait …", retry: "Try again",
    authentication_required: "Please sign in.", invalid_credentials: "Incorrect email or password.",
    permission_denied: "Access denied.", csrf_failed: "The security check failed. Please try again.",
    rate_limited: "Too many attempts. Please wait one minute.",
    validation_error: "Please check your entries.", unavailable: "The service is currently unavailable.",
    invalidEmail: "Enter a valid email address.", invalidPassword: "Enter a valid password.",
  },
};

export default function AuthScreen({ protectedPage, companyId }: { protectedPage: boolean; companyId?: string }) {
  const [language, setLanguage] = useState<"de" | "en">("de");
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [error, setError] = useState<AuthError>();
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const t = messages[language];
  const destination = (path: string) => path + (document.documentElement.lang === "en" ? "?lang=en" : "");

  useEffect(() => {
    const lang = new URLSearchParams(location.search).get("lang") === "en" ? "en" : "de";
    document.documentElement.lang = lang;
    let controller: AbortController | undefined;
    async function identify() {
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      if (protectedPage) setUser(undefined);
      setError(undefined);
      setLanguage(lang);
      try {
        const result = await session.me(signal);
        if (signal.aborted) return;
        if (protectedPage) setUser(result.user);
        else location.replace(destination("/app"));
      } catch (failure) {
        if (signal.aborted) return;
        if (failure instanceof AuthError && failure.code === "authentication_required") {
          if (protectedPage) location.replace(destination("/login"));
          else setUser(null);
        } else setError(failure instanceof AuthError ? failure : new AuthError("unavailable"));
      }
    }
    void identify();
    function hide(event: PageTransitionEvent) {
      if (event.persisted) document.body.hidden = true;
    }
    function restore(event: PageTransitionEvent) {
      if (event.persisted) location.reload();
    }
    function refreshVisibleSession() {
      if (protectedPage && !document.hidden && !submitting.current) void identify();
    }
    document.addEventListener("visibilitychange", refreshVisibleSession);
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", restore);
    return () => {
      controller?.abort();
      document.removeEventListener("visibilitychange", refreshVisibleSession);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", restore);
    };
  }, [protectedPage]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    if (!protectedPage && !form.checkValidity()) {
      const fields = Array.from(form.querySelectorAll<HTMLInputElement>("input:invalid"));
      setError(new AuthError("validation_error", fields.map(field => field.name)));
      fields[0]?.focus();
      return;
    }
    submitting.current = true;
    setBusy(true);
    setError(undefined);
    try {
      if (protectedPage) {
        await session.logout();
        setUser(undefined);
        location.replace(destination("/login"));
      } else {
        await session.login(String(data.get("email")), String(data.get("password")));
        form.reset();
        location.replace(destination("/app"));
      }
    } catch (failure) {
      const issue = failure instanceof AuthError ? failure : new AuthError("unavailable");
      if (issue.code === "authentication_required" && protectedPage) location.replace(destination("/login"));
      else setError(issue);
      submitting.current = false;
      setBusy(false);
    }
  }

  return <main className="auth" lang={language}>
    <nav aria-label={language === "de" ? "Sprache" : "Language"}>
      <a href="?lang=de" lang="de" aria-current={language === "de" ? "true" : undefined}>Deutsch</a>
      <a href="?lang=en" lang="en" aria-current={language === "en" ? "true" : undefined}>English</a>
    </nav>
    <h1>{protectedPage ? t.account : t.login}</h1>
    {error && <p id="auth-error" role="alert">{error.fields.includes("email") ? t.invalidEmail :
      error.fields.includes("password") ? t.invalidPassword : t[error.code] ?? t.unavailable}</p>}
    {user === undefined ? (error ? <button onClick={() => location.reload()}>{t.retry}</button> :
      <p role="status">{t.loading}</p>) : <form onSubmit={submit} noValidate>
      {user ? <p>{user.email}</p> : <>
        <label>{t.email}<input type="text" inputMode="email" autoCapitalize="none" spellCheck={false} name="email" autoComplete="username" required
          aria-invalid={error?.fields.includes("email")} aria-describedby={error ? "auth-error" : undefined} /></label>
        <label>{t.password}<input type="password" name="password" autoComplete="current-password" required
          aria-invalid={error?.fields.includes("password")} aria-describedby={error ? "auth-error" : undefined} /></label>
      </>}
      <button disabled={busy}>{busy ? t.loading : protectedPage ? t.logout : t.login}</button>
    </form>}
    {protectedPage && user && <Companies key={user.id + "/" + (companyId ?? "")} language={language} companyId={companyId} />}
  </main>;
}
