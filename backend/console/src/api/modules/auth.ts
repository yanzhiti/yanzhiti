import { request, ApiError } from "../request";

export interface LoginResponse {
  token: string;
  username: string;
  message?: string;
}

export interface AuthStatusResponse {
  enabled: boolean;
  has_users: boolean;
}

/** Extract detail from ApiError body, falling back to a default message. */
function detailFromError(e: unknown, fallback: string): never {
  if (e instanceof ApiError) {
    const body = e.body as { detail?: string } | undefined;
    throw new Error(body?.detail || fallback);
  }
  throw e;
}

export const authApi = {
  login: async (username: string, password: string): Promise<LoginResponse> => {
    try {
      return await request<LoginResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
        skipAuthRedirect: true,
      });
    } catch (e) {
      detailFromError(e, "Login failed");
    }
  },

  register: async (
    username: string,
    password: string,
  ): Promise<LoginResponse> => {
    try {
      return await request<LoginResponse>("/auth/register", {
        method: "POST",
        body: JSON.stringify({ username, password }),
        skipAuthRedirect: true,
      });
    } catch (e) {
      detailFromError(e, "Registration failed");
    }
  },

  getStatus: async (): Promise<AuthStatusResponse> => {
    try {
      return await request<AuthStatusResponse>("/auth/status", {
        skipAuthRedirect: true,
      });
    } catch (e) {
      if (e instanceof ApiError) {
        throw new Error("Failed to check auth status");
      }
      throw e;
    }
  },

  updateProfile: async (
    currentPassword: string,
    newUsername?: string,
    newPassword?: string,
  ): Promise<LoginResponse> => {
    try {
      return await request<LoginResponse>("/auth/update-profile", {
        method: "POST",
        body: JSON.stringify({
          current_password: currentPassword,
          new_username: newUsername || null,
          new_password: newPassword || null,
        }),
        skipAuthRedirect: true,
      });
    } catch (e) {
      detailFromError(e, "Update failed");
    }
  },
};
