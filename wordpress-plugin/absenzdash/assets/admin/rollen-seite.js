(function () {
	function zeigeHinweis(auswahl, text) {
		var hinweis = document.createElement('span');
		hinweis.className = 'description absenzdash-vorschlag-hinweis';
		hinweis.style.marginLeft = '0.5em';
		hinweis.textContent = text;
		auswahl.parentNode.appendChild(hinweis);
		return hinweis;
	}

	function ladeUndBefuelle() {
		var fehlerBox = document.getElementById('absenzdash-fehler');
		fetch(absenzdashRollenConfig.restUrl + '/admin/webuntis-teachers', {
			headers: { 'X-WP-Nonce': absenzdashRollenConfig.nonce }
		})
			.then(function (antwort) {
				if (!antwort.ok) {
					throw new Error('HTTP ' + antwort.status);
				}
				return antwort.json();
			})
			.then(function (lehrkraefte) {
				var auswahlListe = Array.prototype.slice.call(
					document.querySelectorAll('.absenzdash-kuerzel-auswahl')
				);

				// 1. Alle bereits gespeicherten Kürzel (data-aktuell) einsammeln — ein Vorschlag
				//    darf keiner anderen Zeile ein schon vergebenes Kürzel streitig machen.
				var vergebenAn = {};
				auswahlListe.forEach(function (auswahl) {
					var aktuell = auswahl.dataset.aktuell || '';
					if (aktuell && !vergebenAn[aktuell]) {
						vergebenAn[aktuell] = auswahl.dataset.nutzerName || '';
					}
				});

				// 2. Optionen befüllen und je Zeile ohne gespeichertes Kürzel die Vorschlags-ID ermitteln.
				var vorschlagIdJeAuswahl = [];
				var anzahlJeVorschlagId = {};
				auswahlListe.forEach(function (auswahl, index) {
					var aktuell = auswahl.dataset.aktuell || '';
					var vorschlagKuerzel = (auswahl.dataset.vorschlag || '').toUpperCase();
					var vorschlagId = '';

					lehrkraefte.forEach(function (lehrkraft) {
						var wert = String(lehrkraft.id);
						if (wert === aktuell) {
							// Bereits als vorausgewählte Option serverseitig gerendert (siehe
							// render_seite()) — nicht doppelt hinzufügen, aber das dort per
							// Fallback als rohe numerische ID gesetzte Label jetzt durch das
							// echte Kürzel ersetzen.
							var bestehendeOption = auswahl.querySelector('option[value="' + wert + '"]');
							if (bestehendeOption) {
								bestehendeOption.textContent = lehrkraft.kuerzel;
							}
						} else {
							var option = document.createElement('option');
							option.value = wert;
							option.textContent = lehrkraft.kuerzel;
							auswahl.appendChild(option);
						}
						if (!vorschlagId && vorschlagKuerzel && lehrkraft.kuerzel.toUpperCase() === vorschlagKuerzel) {
							vorschlagId = wert;
						}
					});

					if (aktuell) {
						// Gespeichertes Kürzel gewinnt immer gegen den Vorschlag.
						vorschlagId = '';
					}
					vorschlagIdJeAuswahl[index] = vorschlagId;
					if (vorschlagId) {
						anzahlJeVorschlagId[vorschlagId] = (anzahlJeVorschlagId[vorschlagId] || 0) + 1;
					}
				});

				// 3. Entscheiden: Vorschlag nur übernehmen, wenn er eindeutig und noch frei ist.
				var vorschlagHinweise = [];
				auswahlListe.forEach(function (auswahl, index) {
					var aktuell = auswahl.dataset.aktuell || '';
					var vorschlagId = vorschlagIdJeAuswahl[index];
					var vorschlagKuerzel = auswahl.dataset.vorschlag || '';
					var markierung = auswahl.parentNode.querySelector('.absenzdash-vorschlag-angewendet');

					if (aktuell) {
						auswahl.value = aktuell;
						return;
					}
					if (!vorschlagId) {
						return;
					}
					if (Object.prototype.hasOwnProperty.call(vergebenAn, vorschlagId)) {
						zeigeHinweis(
							auswahl,
							'Vorschlag „' + vorschlagKuerzel + '“ aus VertretungsFlow nicht übernommen – bereits bei '
								+ (vergebenAn[vorschlagId] || 'einem anderen Nutzer') + ' vergeben'
						);
						return;
					}
					if (anzahlJeVorschlagId[vorschlagId] > 1) {
						zeigeHinweis(
							auswahl,
							'Vorschlag „' + vorschlagKuerzel + '“ aus VertretungsFlow nicht übernommen – mehreren Nutzern vorgeschlagen'
						);
						return;
					}

					auswahl.value = vorschlagId;
					if (markierung) {
						markierung.value = '1';
					}
					vorschlagHinweise[index] = zeigeHinweis(auswahl, '(Vorschlag aus VertretungsFlow)');
				});

				function entferneVorschlagHinweis(index) {
					var hinweis = vorschlagHinweise[index];
					if (hinweis && hinweis.parentNode) {
						hinweis.parentNode.removeChild(hinweis);
					}
					vorschlagHinweise[index] = null;
				}

				// 4. Manuelle Auswahl durch den Admin: die eigene Zeile gilt nicht mehr als Vorschlag,
				//    und automatisch vorausgewählte Vorschläge anderer Zeilen mit demselben Kürzel
				//    werden zurückgenommen — sonst schlägt das Speichern als Duplikat fehl.
				auswahlListe.forEach(function (auswahl, index) {
					auswahl.addEventListener('change', function () {
						var eigeneMarkierung = auswahl.parentNode.querySelector('.absenzdash-vorschlag-angewendet');
						if (eigeneMarkierung) {
							eigeneMarkierung.value = '0';
						}
						entferneVorschlagHinweis(index);

						var wert = auswahl.value;
						if (!wert) {
							return;
						}
						auswahlListe.forEach(function (andere, andererIndex) {
							if (andere === auswahl || andere.value !== wert) {
								return;
							}
							var markierung = andere.parentNode.querySelector('.absenzdash-vorschlag-angewendet');
							if (!markierung || markierung.value !== '1') {
								return;
							}
							andere.value = '';
							markierung.value = '0';
							entferneVorschlagHinweis(andererIndex);
							zeigeHinweis(
								andere,
								'Vorschlag „' + (andere.dataset.vorschlag || '') + '“ aus VertretungsFlow zurückgenommen – bei '
									+ (auswahl.dataset.nutzerName || 'einem anderen Nutzer') + ' manuell vergeben'
							);
						});
					});
				});
			})
			.catch(function (fehler) {
				fehlerBox.textContent = 'WebUntis-Kürzelliste konnte nicht geladen werden: ' + fehler.message;
			});
	}

	document.addEventListener('DOMContentLoaded', ladeUndBefuelle);
})();
