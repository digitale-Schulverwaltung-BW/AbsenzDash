import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { KlassenbuchTable } from "./KlassenbuchTable";

describe("KlassenbuchTable", () => {
  it("resolves kategorie_id to its long_name", () => {
    render(
      <KlassenbuchTable
        eintraege={[{ id: 1, kategorie_id: 3, datum: "2026-02-01", text: "Gestört", lesson_id: 1, zaehlt: true }]}
        classregCategories={[{ id: 3, name: "LSU", long_name: "Lehrstoffunterbrechung" }]}
      />,
    );

    expect(screen.getByText("Lehrstoffunterbrechung")).toBeInTheDocument();
    expect(screen.getByText("Gestört")).toBeInTheDocument();
  });

  it("marks entries of non-counting categories with „zählt nicht“", () => {
    render(
      <KlassenbuchTable
        eintraege={[
          { id: 1, kategorie_id: 3, datum: "2026-02-01", text: "Gestört", lesson_id: 1, zaehlt: true },
          { id: 2, kategorie_id: 4, datum: "2026-02-02", text: "Info an Eltern", lesson_id: null, zaehlt: false },
        ]}
        classregCategories={[
          { id: 3, name: "LSU", long_name: "Lehrstoffunterbrechung" },
          { id: 4, name: "INFO", long_name: "Information" },
        ]}
      />,
    );

    expect(screen.getAllByText("zählt nicht")).toHaveLength(1);
    const nichtZaehlendeZeile = screen.getByText("Info an Eltern").closest("tr");
    expect(nichtZaehlendeZeile).toHaveTextContent("zählt nicht");
    expect(screen.getByText("Gestört").closest("tr")).not.toHaveTextContent("zählt nicht");
  });
});
