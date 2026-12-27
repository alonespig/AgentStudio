export type User = {
  id: number;
  email: string;
  is_admin: boolean;
  active: boolean;
  must_change_password: boolean;
  created_at: string;
};
export type Session = { user: User | null };
export type Issued = { account: User; temporary_password: string };
export type Project = {
  id: number;
  name: string;
  description: string;
  skills: string[];
  repository: null | {
    private?: boolean;
    description?: string;
    full_name: string;
    branch: string;
    sha: string;
    truncated: boolean;
    entries: { name: string; folder: boolean }[];
  };
  created_at: string;
};
export type Skill = {
  id: string;
  title: string;
  description: string;
  revision: string;
};
export type Provider = {
  vendor: string;
  suffix: string;
  models: string[];
  checked_at: string | null;
};
export async function api<T>(
  path: string,
  body?: unknown,
  method = body === undefined ? "GET" : "POST",
): Promise<T> {
  const response = await fetch("/api" + path, {
    method,
    headers: { "Content-Type": "application/json", "X-Studio-Request": "1" },
    body: JSON.stringify(body),
  }).catch(() => {
    throw new Error("无法连接 API，请检查网络与服务状态");
  });
  if (!response.ok) {
    if (response.status === 401 && path != "/auth/login")
      window.dispatchEvent(new Event("studio-logout"));
    const detail = (await response.json().catch(() => ({}))).detail;
    throw new Error(
      typeof detail === "string" ? detail : "请求失败，请稍后重试",
    );
  }
  return response.status === 204 ? (undefined as T) : response.json();
}
