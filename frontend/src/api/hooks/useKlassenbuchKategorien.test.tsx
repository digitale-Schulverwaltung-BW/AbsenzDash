import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../client";
import type { KlassenbuchKategorie } from "../types";
import { useKlassenbuchKategorien } from "./useKlassenbuchKategorien";
import { useUpdateKlassenbuchKategorien } from "./useUpdateKlassenbuchKategorien";

const KATEGORIE: KlassenbuchKategorie = {
  id: 3,
  name: "LSU",
  long_name: "Lehrstoffunterbrechung",
  group_name: "Verhalten",
  zaehlt: true,
  ist_systemkategorie: false,
  anzahl_eintraege_aktuelles_schuljahr: 12,
};

function setup() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  function wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  }
  return { queryClient, wrapper };
}

describe("useKlassenbuchKategorien", () => {
  it("fetches admin/klassenbuch-kategorien", async () => {
    const { wrapper } = setup();
    const get = vi.spyOn(client, "apiGet").mockResolvedValue([KATEGORIE]);

    const { result } = renderHook(() => useKlassenbuchKategorien(), { wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith("admin/klassenbuch-kategorien");
    expect(result.current.data?.[0].name).toBe("LSU");
  });
});

describe("useUpdateKlassenbuchKategorien", () => {
  it("puts the updates and stores the returned list in the query cache", async () => {
    const { queryClient, wrapper } = setup();
    const aktualisiert = [{ ...KATEGORIE, zaehlt: false }];
    const put = vi.spyOn(client, "apiPut").mockResolvedValue(aktualisiert);

    const { result } = renderHook(() => useUpdateKlassenbuchKategorien(), { wrapper });
    act(() => result.current.mutate([{ id: 3, zaehlt: false }]));
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(put).toHaveBeenCalledWith("admin/klassenbuch-kategorien", [{ id: 3, zaehlt: false }]);
    expect(queryClient.getQueryData(["admin", "klassenbuch-kategorien"])).toEqual(aktualisiert);
  });
});
