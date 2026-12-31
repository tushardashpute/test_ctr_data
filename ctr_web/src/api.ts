export type User = { username: string; display_name: string; role: string; role_label: string };
export type Row = Record<string, string>;
export type Queue = { total: number; page: number; pageSize: number; pages: number; dates: string[]; statuses: string[]; columns: string[]; rows: Row[] };

let token = sessionStorage.getItem("ctr_token") ?? "";
export const setToken = (t: string) => { token = t; t ? sessionStorage.setItem("ctr_token", t) : sessionStorage.removeItem("ctr_token"); };
export const hasToken = () => token !== "";

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, { ...init, headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}`, ...(init.headers ?? {}) } });
  if (response.status === 401 && path !== "/api/login") { setToken(""); location.reload(); }
  if (!response.ok) throw new Error((await response.json().catch(() => ({ detail: response.statusText }))).detail ?? response.statusText);
  return response.json() as Promise<T>;
}
