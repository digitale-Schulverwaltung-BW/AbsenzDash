import { useQuery } from "@tanstack/react-query";
import { apiGet } from "../client";
import type { KlassenbuchKategorie } from "../types";

export function useKlassenbuchKategorien() {
  return useQuery({
    queryKey: ["admin", "klassenbuch-kategorien"],
    queryFn: () => apiGet<KlassenbuchKategorie[]>("admin/klassenbuch-kategorien"),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
}
