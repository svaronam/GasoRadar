# GasoRadar

Gasolineras más baratas **cerca de casa y de camino** en los trayectos de cada día, con los precios
oficiales del Ministerio (los mismos del [Geoportal de Gasolineras](https://geoportalgasolineras.es)).
Corre en una Raspberry Pi y se consulta desde el móvil o el PC.

## Qué hace

- **Cerca de casa**: gasolineras ordenadas por precio o distancia, con un selector de distancia (5–150 km).
- **De camino**: para cada trayecto habitual (Bilbao, Santander, Los Corrales de Buelna…) calcula la ruta
  por carretera y enseña solo las gasolineras a menos de X km de ella, con el kilómetro del trayecto
  donde quedan. «Cómo llegar» abre Google Maps con la parada ya metida en la ruta.
- **Evolución** de la más barata y de la media de la zona (30 días, 90 días o 1 año) y lo que ahorras al llenar.
- **Avisos** a través del [Pi Monitor](https://github.com/svaronam/pi-monitor): resumen diario (también
  de camino a cada destino), aviso si la más barata baja de un precio y si marca el mínimo de N días.
- Descarga solo las provincias que caen dentro de la distancia máxima, y solo guarda esas gasolineras.

## Arquitectura

```
 Ministerio (precios)      OSRM (rutas, una vez)
          │                       │
          ▼                       ▼
     gasoradar.py en la Raspberry Pi ── SQLite (histórico)
          │  panel web + API (puerto 8807)       │ avisos
          ▼                                      ▼
   App Android (WebView) · navegador        Pi Monitor
```

- Servidor en **Python 3 sin dependencias** (solo librería estándar): `http.server`, `sqlite3`, `urllib`.
- Distancia a la ruta: proyección local en km y distancia punto–segmento sobre el trazado de OSRM
  (con un trazado aproximado de reserva si OSRM no responde).
- App **Android en Kotlin** que abre el panel; GitHub Actions la compila y la publica en Releases.

## Instalar en la Pi

```bash
git clone https://github.com/svaronam/gasoradar && cd gasoradar   # o copia los archivos
sudo bash install.sh
```

Enseña la dirección del panel (`http://homelab2:8807`) y la clave para cambiar ajustes desde el panel.

## App

La última APK está en **Releases**. Por defecto abre `http://homelab2:8807` (por Tailscale);
la dirección se cambia desde el pie del panel («Servidor de la app») o desde la pantalla de sin conexión.

Para compilarla, el repositorio necesita dos secretos de Actions con la clave de firma:
`KEYSTORE_BASE64` y `KEYSTORE_PASSWORD`.

## Archivos

```
gasoradar.py    servidor: descargas, rutas, avisos y API
index.html      panel web
install.sh      instalador (servicio systemd)
app-android/    app Android
```

`config.json` (ajustes y clave) y `data/` (histórico) se crean en la Pi y no se suben al repositorio.
