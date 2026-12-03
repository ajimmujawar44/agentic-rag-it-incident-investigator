import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ThemeProvider } from "../../context/ThemeContext.jsx";
import AppLayout from "./AppLayout.jsx";

describe("AppLayout developer credit", () => {
  it("shows one subtle GitHub profile credit across shared pages", () => {
    render(
      <MemoryRouter
        initialEntries={["/"]}
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
      >
        <ThemeProvider>
          <Routes>
            <Route
              element={
                <AppLayout
                  health={{ status: "connected" }}
                  onRefreshHealth={vi.fn()}
                  notify={vi.fn()}
                />
              }
            >
              <Route index element={<main>Dashboard content</main>} />
            </Route>
          </Routes>
        </ThemeProvider>
      </MemoryRouter>,
    );

    expect(screen.getByText("Dashboard content")).toBeInTheDocument();
    expect(
      screen.getByText("Ajim S. Mujawar", { selector: ".profile-copy strong" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Developed by", { selector: ".profile-copy span" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("AM", { selector: ".avatar" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("AM", { selector: ".topbar-avatar" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Ajim S. Mujawar")).toHaveLength(2);
    expect(
      screen.getByRole("link", { name: "Ajim S. Mujawar on GitHub" }),
    ).toHaveAttribute("href", "https://github.com/ajimmujawar44");
    expect(
      screen.getByRole("link", { name: "Ajim S. Mujawar on GitHub" }),
    ).toHaveAttribute("target", "_blank");
    expect(
      screen.getByRole("link", { name: "Ajim S. Mujawar on GitHub" }),
    ).toHaveAttribute("rel", "noopener noreferrer");
  });
});
