import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api";
import * as api from "../api";
import { SignInPage } from "./SignInPage";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("SignInPage", () => {
  it("clears emailRetryTimer interval on unmount", async () => {
    vi.spyOn(api, "getAuthConfig").mockResolvedValue({
      platform_auth_enabled: true,
      turnstile_site_key: null,
      apps_shell_url: "https://apps.wuchuan.xyz",
      tailscale_header_auth_enabled: true,
    });
    vi.spyOn(api, "requestBillSigninCode").mockRejectedValue(
      new ApiError("Too many requests", "rate_limited", 30),
    );
    const clearSpy = vi.spyOn(window, "clearInterval");

    const { unmount } = render(<SignInPage />);
    const email = await screen.findByLabelText("Email");
    fireEvent.change(email, { target: { value: "owner@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Send code" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Too many requests. Try again in/,
      );
    });

    clearSpy.mockClear();
    unmount();
    expect(clearSpy).toHaveBeenCalledTimes(1);
  });
});
