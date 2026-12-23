export function isDemoModeEnabled(): boolean {
  return import.meta.env.VITE_DEMO_MODE !== "false";
}

export function getApiBaseUrl(): string {
  return (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";
}
