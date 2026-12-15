import { request } from "./client";

export type StaffRole = "agent" | "supervisor";
export type StaffMember = {
  id: string;
  role: StaffRole;
  accounts: string[];
  enabled: boolean;
  updated_at?: number;
  updated_by?: string;
};

export type StaffPermissions = Pick<StaffMember, "role" | "accounts">;
type StaffChange = { staff: StaffMember };
type IssuedCredential = StaffChange & { temporary_password: string };

export type ImportCounts = {
  products: number;
  orders: number;
  tracking_events: number;
};

const staffPath = "/api/admin/staff";

export const adminApi = {
  listStaff: (signal?: AbortSignal) =>
    request<{ staff: StaffMember[] }>(staffPath, { signal, cache: "no-store" }),
  createStaff: (id: string, permissions: StaffPermissions) =>
    request<IssuedCredential>(staffPath, { method: "POST", body: { id, ...permissions } }),
  updateStaff: (id: string, change: Partial<StaffPermissions & Pick<StaffMember, "enabled">>) =>
    request<StaffChange>(`${staffPath}/${encodeURIComponent(id)}`, { method: "PATCH", body: change }),
  resetPassword: (id: string) =>
    request<IssuedCredential>(`${staffPath}/${encodeURIComponent(id)}/reset-password`, { method: "POST" }),
  importBusiness: (payload: Record<string, unknown>) =>
    request<ImportCounts>("/api/admin/business/import", { method: "POST", body: payload })
};
