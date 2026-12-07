import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useKlassenbuchKategorien } from "../../api/hooks/useKlassenbuchKategorien";
import { useUpdateKlassenbuchKategorien } from "../../api/hooks/useUpdateKlassenbuchKategorien";
import type { KlassenbuchKategorie } from "../../api/types";
import { KlassenbuchKategorien } from "./KlassenbuchKategorien";

vi.mock("../../api/hooks/useKlassenbuchKategorien");
vi.mock("../../api/hooks/useUpdateKlassenbuchKategorien");

const KATEGORIEN: KlassenbuchKategorie[] = [
  {
    id: 3,
    name: "LSU",
    long_name: "Lehrstoffunterbrechung",
    group_name: "Verhalten",
    zaehlt: true,
    ist_systemkategorie: false,
    anzahl_eintraege_aktuelles_schuljahr: 12,
  },
  {
    id: 4,
    name: "INFO",
    long_name: null,
    group_name: null,
    zaehlt: false,
    ist_systemkategorie: false,
    anzahl_eintraege_aktuelles_schuljahr: 0,
  },
  {
    id: 99,
    name: "(ohne Kategorie)",
    long_name: null,
    group_name: null,
    zaehlt: true,
    ist_systemkategorie: true,
    anzahl_eintraege_aktuelles_schuljahr: 5,
  },
];

function mockHooks({ mutate = vi.fn(), error = null as unknown, isSuccess = false } = {}) {
  vi.mocked(useKlassenbuchKategorien).mockReturnValue({ data: KATEGORIEN, isLoading: false, isError: false } as any);
  vi.mocked(useUpdateKlassenbuchKategorien).mockReturnValue({ mutate, isPending: false, error, isSuccess } as any);
  return mutate;
}

function renderPage() {
  return render(
    <MemoryRouter>
      <KlassenbuchKategorien />
    </MemoryRouter>,
  );
}

describe("KlassenbuchKategorien", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders all categories with name, long name, group, count and checkbox", () => {
    mockHooks();
    renderPage();

    expect(screen.getByText("LSU")).toBeInTheDocument();
    expect(screen.getByText("Lehrstoffunterbrechung")).toBeInTheDocument();
    expect(screen.getByText("Verhalten")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByLabelText("Zählt mit: LSU")).toBeChecked();
    expect(screen.getByLabelText("Zählt mit: INFO")).not.toBeChecked();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("explains the system category and shows the sync hint with a link to the sync settings", () => {
    mockHooks();
    renderPage();

    expect(screen.getByText("Einträge, die in WebUntis ohne Kategorie erfasst wurden")).toBeInTheDocument();
    expect(screen.getByText("(ohne Kategorie)").closest("tr")).toHaveTextContent(
      "Einträge, die in WebUntis ohne Kategorie erfasst wurden",
    );
    expect(screen.getByText(/wirken ab dem nächsten Sync-Lauf/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sync-Einstellungen" })).toHaveAttribute("href", "/admin/sync");
  });

  it("disables saving until something changed, then sends only changed {id, zaehlt}", async () => {
    const mutate = mockHooks();
    renderPage();

    const speichern = screen.getByRole("button", { name: "Speichern" });
    expect(speichern).toBeDisabled();

    await userEvent.click(screen.getByLabelText("Zählt mit: LSU"));
    await userEvent.click(screen.getByLabelText("Zählt mit: (ohne Kategorie)"));
    expect(speichern).toBeEnabled();
    await userEvent.click(speichern);

    expect(mutate).toHaveBeenCalledWith([
      { id: 3, zaehlt: false },
      { id: 99, zaehlt: false },
    ]);
  });

  it("is no longer dirty after toggling back", async () => {
    mockHooks();
    renderPage();

    await userEvent.click(screen.getByLabelText("Zählt mit: INFO"));
    await userEvent.click(screen.getByLabelText("Zählt mit: INFO"));
    expect(screen.getByRole("button", { name: "Speichern" })).toBeDisabled();
  });

  it("shows an error when saving failed", () => {
    mockHooks({ error: new Error("boom") });
    renderPage();

    expect(screen.getByText("Fehler beim Speichern.")).toBeInTheDocument();
  });

  it("shows a success message after saving", () => {
    mockHooks({ isSuccess: true });
    renderPage();

    expect(screen.getByText("Gespeichert.")).toBeInTheDocument();
  });

  it("shows a load error", () => {
    vi.mocked(useKlassenbuchKategorien).mockReturnValue({ data: undefined, isLoading: false, isError: true } as any);
    vi.mocked(useUpdateKlassenbuchKategorien).mockReturnValue({ mutate: vi.fn(), isPending: false, error: null } as any);
    renderPage();

    expect(screen.getByText("Fehler beim Laden der Klassenbuch-Kategorien.")).toBeInTheDocument();
  });
});
