import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useKlassenbuchKategorien } from "../../api/hooks/useKlassenbuchKategorien";
import { useUpdateKlassenbuchKategorien } from "../../api/hooks/useUpdateKlassenbuchKategorien";
import type { KlassenbuchKategorie } from "../../api/types";
import styles from "../../components/StudentDetail/StudentDetail.module.css";
import pageStyles from "./KlassenbuchKategorien.module.css";

export function KlassenbuchKategorien() {
  const { data, isLoading, isError } = useKlassenbuchKategorien();
  const { mutate, isPending, error, isSuccess } = useUpdateKlassenbuchKategorien();
  const [rows, setRows] = useState<KlassenbuchKategorie[]>([]);

  useEffect(() => {
    if (data) {
      setRows(data);
    }
  }, [data]);

  if (isLoading) {
    return <p>Lädt…</p>;
  }
  if (isError || !data) {
    return <p>Fehler beim Laden der Klassenbuch-Kategorien.</p>;
  }

  const original = new Map(data.map((kategorie) => [kategorie.id, kategorie.zaehlt]));
  const geaendert = rows.filter((row) => original.get(row.id) !== row.zaehlt);
  const dirty = geaendert.length > 0;

  function toggle(id: number) {
    setRows((current) => current.map((row) => (row.id === id ? { ...row, zaehlt: !row.zaehlt } : row)));
  }

  function save() {
    mutate(geaendert.map((row) => ({ id: row.id, zaehlt: row.zaehlt })));
  }

  return (
    <section className={styles.section}>
      <h3>Klassenbuch-Kategorien</h3>
      <p>
        Namen und Gruppen werden automatisch beim WebUntis-Sync übernommen und können hier nicht geändert werden — nur
        ob Einträge einer Kategorie in Zählerstände und Eskalationsstufen einfließen. Nicht zählende Einträge bleiben in
        der Schüleransicht und im PDF-Export sichtbar und sind dort als „zählt nicht“ markiert.
      </p>
      <p className={pageStyles.hinweis}>
        Änderungen an Zählerständen und Eskalationsstufen wirken ab dem nächsten Sync-Lauf – über ‚Sync jetzt
        ausführen‘ sofort (siehe <Link to="/admin/sync">Sync-Einstellungen</Link>).
      </p>
      <table className={styles.table}>
        <thead>
          <tr>
            <th>Name</th>
            <th>Langname</th>
            <th>Gruppe</th>
            <th className={pageStyles.anzahl}>Einträge (aktuelles Schuljahr)</th>
            <th>Zählt mit</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id} className={row.ist_systemkategorie ? pageStyles.systemRow : undefined}>
              <td>
                {row.name}
                {row.ist_systemkategorie && (
                  <span className={pageStyles.systemHint}>
                    Einträge, die in WebUntis ohne Kategorie erfasst wurden
                  </span>
                )}
              </td>
              <td>{row.long_name ?? "—"}</td>
              <td>{row.group_name ?? "—"}</td>
              <td className={pageStyles.anzahl}>{row.anzahl_eintraege_aktuelles_schuljahr}</td>
              <td>
                <input
                  aria-label={`Zählt mit: ${row.name}`}
                  type="checkbox"
                  checked={row.zaehlt}
                  onChange={() => toggle(row.id)}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" onClick={save} disabled={isPending || !dirty}>
        Speichern
      </button>
      {error && <p className={styles.formError}>Fehler beim Speichern.</p>}
      {isSuccess && !error && !dirty && <p>Gespeichert.</p>}
    </section>
  );
}
