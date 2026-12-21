const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";

export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export async function apiFetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: {
        Accept: "application/json",
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError("Backend API is unreachable.", 0, "BACKEND_DOWN");
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    let code: string | undefined;
    try {
      const payload = (await response.json()) as { detail?: string; code?: string };
      if (typeof payload.detail === "string") {
        detail = payload.detail;
      }
      if (typeof payload.code === "string") {
        code = payload.code;
      }
    } catch {
      // Keep generic message when body is non-JSON.
    }
    throw new ApiError(detail, response.status, code);
  }

  return (await response.json()) as T;
}
