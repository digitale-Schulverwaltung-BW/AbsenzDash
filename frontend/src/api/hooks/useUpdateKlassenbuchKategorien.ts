import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiPut } from "../client";
import type { KlassenbuchKategorie, KlassenbuchKategorieUpdate } from "../types";

export function useUpdateKlassenbuchKategorien() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (updates: KlassenbuchKategorieUpdate[]) =>
      apiPut<KlassenbuchKategorie[]>("admin/klassenbuch-kategorien", updates),
    // Der PUT liefert die vollständige, aktualisierte Liste zurück – direkt in den Cache übernehmen.
    onSuccess: (data) => queryClient.setQueryData(["admin", "klassenbuch-kategorien"], data),
  });
}
