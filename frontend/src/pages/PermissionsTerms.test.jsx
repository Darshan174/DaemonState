import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import PermissionsTerms from "./PermissionsTerms";


describe("PermissionsTerms", () => {
  it("documents the MIT open-source license and links to repository legal files", () => {
    render(
      <MemoryRouter>
        <PermissionsTerms />
      </MemoryRouter>,
    );

    expect(screen.getByRole("heading", { name: "Permissions & terms" }))
      .toBeInTheDocument();
    expect(screen.getByText(/plain-language guide/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Read MIT license/i }))
      .toHaveAttribute(
        "href",
        "https://github.com/Darshan174/DaemonState/blob/main/LICENSE",
      );
    expect(screen.getByRole("link", { name: /View GitHub repository/i }))
      .toHaveAttribute("href", "https://github.com/Darshan174/DaemonState");
    expect(screen.getByRole("heading", { name: "What the MIT License permits" }))
      .toBeInTheDocument();
    expect(screen.getByRole("link", { name: "privacy notice" }))
      .toHaveAttribute("href", "/privacy");
  });
});
