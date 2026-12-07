export type User = { id: number; email: string };
export type ErrorCode = "authentication_required" | "invalid_credentials" | "permission_denied"
  | "csrf_failed" | "rate_limited" | "validation_error" | "unavailable";

export class AuthError extends Error {
  constructor(public code: ErrorCode, public fields: string[] = []) {
    super(code);
  }
}

async function request(endpoint: string, options?: RequestInit): Promise<Response> {
  const response = await fetch(`/api/v1/auth/${endpoint}/`, {
    credentials: "same-origin", cache: "no-store", ...options,
  });
  if (!response.ok) {
    const { error } = await response.json().catch(() => ({}));
    throw new AuthError(error?.code ?? "unavailable", Object.keys(error?.fields ?? {}));
  }
  return response;
}

async function post(endpoint: string, body?: string) {
  const { csrfToken }: { csrfToken: string } = await (await request("csrf")).json();
  return request(endpoint, {
    method: "POST", body,
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
  });
}

export const session = {
  me: async (signal: AbortSignal): Promise<{ user: User }> => (await request("me", { signal })).json(),
  login: (email: string, password: string) =>
    post("login", JSON.stringify({ email, password })),
  logout: () => post("logout"),
};
