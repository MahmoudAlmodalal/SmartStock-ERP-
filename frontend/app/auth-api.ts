export type User = { id: number; email: string };
export type ErrorCode = "authentication_required" | "invalid_credentials" | "permission_denied"
  | "csrf_failed" | "rate_limited" | "validation_error" | "unavailable";

export class AuthError extends Error {
  constructor(public code: ErrorCode, public fields: string[] = []) {
    super(code);
  }
}

export async function request(endpoint: string, options?: RequestInit): Promise<Response> {
  const response = await fetch(`/api/v1/${endpoint}/`, {
    credentials: "same-origin", cache: "no-store", ...options,
  });
  if (!response.ok) {
    const { error } = await response.json().catch(() => ({}));
    throw new AuthError(error?.code ?? "unavailable", Object.keys(error?.fields ?? {}));
  }
  return response;
}

export async function write(endpoint: string, body?: string, method = "POST") {
  const { csrfToken }: { csrfToken: string } = await (await request("auth/csrf")).json();
  return request(endpoint, {
    method, body,
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
  });
}

export const session = {
  me: async (signal: AbortSignal): Promise<{ user: User }> => (await request("auth/me", { signal })).json(),
  login: (email: string, password: string) =>
    write("auth/login", JSON.stringify({ email, password })),
  logout: () => write("auth/logout"),
};
