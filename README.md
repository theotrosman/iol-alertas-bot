# iol-alertas

Sistema de alertas de inversión para una cuenta de **InvertirOnline (IOL, Argentina)**, con un **bot de Telegram** al
que le podés preguntar cosas. Mira el mercado cada 15 minutos, te avisa compras y ventas con reglas **probadas con
backtest y prueba ciega**, te manda un resumen diario por mail y contesta por Telegram con los números de tu cuenta en
vivo. Además tiene una **billetera web** cifrada con todo tu historial y un **piloto automático** opcional que opera
con esas mismas reglas (arranca en simulado, con plata ficticia).

Cada persona arma **su propia copia privada**: tu bot, tus claves, tus datos. Nada de tu cuenta pasa por este repo.

> ⚠️ **No es asesoramiento financiero.** Es una herramienta que aplica reglas estadísticas sobre precios pasados. Los
> resultados pasados no garantizan nada. Por defecto el sistema **no compra ni vende solo**: el piloto automático viene
> en modo simulado y solo manda órdenes reales a IOL si vos lo pasás a real desde Telegram.

> Todo está en castellano rioplatense, incluido el código: los mensajes, comentarios y nombres están pensados para que se
> entiendan sin ser programador.

---

## Índice

1. [Cómo decide: ciencia de datos](#cómo-decide-ciencia-de-datos)
2. [Cómo está armado](#cómo-está-armado)
3. [Instalación paso a paso (tu propio bot)](#instalación-paso-a-paso-tu-propio-bot)
4. [Privacidad: qué datos tuyos se guardan y dónde](#privacidad-qué-datos-tuyos-se-guardan-y-dónde)
5. [Configuración](#configuración)
6. [El día a día](#el-día-a-día-hora-argentina-lunes-a-viernes)
7. [El bot de Telegram](#el-bot-de-telegram)
8. [Billetera web](#billetera-web)
9. [Piloto automático](#piloto-automático)
10. [Archivos, workflows y pruebas](#archivos)

---

## Cómo decide: ciencia de datos

Los gráficos de esta sección salen de `python ciencia_datos.py`, que corre **el mismo backtest que usa el sistema en
vivo** sobre ~3 años de precios diarios de 97 títulos (43 acciones argentinas y 54 CEDEARs, nov-2023 → nov-2026). Usan
**solo precios públicos de mercado**, ningún dato de ninguna cuenta. Podés regenerarlos con tus propios datos (ver
[más abajo](#regenerar-los-gráficos)).

### 1. Las reglas se eligen con una parte de los datos y se prueban a ciegas con otra

Cada regla de compra (RSI, cruces de medias, caídas fuertes, impulso, etc.) se evalúa en dos períodos:

- **Selección** (hasta el `corte_seleccion`, 2025-09-01): acá se decide qué reglas sirven.
- **Prueba ciega** (después del corte): datos que la selección **nunca vio**.

Una regla se activa **solo** si gana plata **neta de comisiones** y le gana a "entrar cualquier día" **en las dos
partes**, con suficientes operaciones y un estadístico t > 1,5 (señales de la misma semana cuentan como una sola, para
no contar 15 veces la misma caída del mercado).

![Selección vs prueba ciega](docs/graficos/1_seleccion_vs_prueba_ciega.png)

Fijate que **la mayoría de las reglas no pasa**: varias que se veían bien en selección dieron negativo en la prueba
ciega. Ese es justamente el filtro contra el sobreajuste. Con estos datos quedaron activas **4 reglas de "rebote" en
CEDEARs**; en acciones argentinas **ninguna regla de compra** le ganó a las comisiones.

### 2. Cuánto gana cada regla, neto, en datos nuevos

![Retorno por regla en CEDEARs](docs/graficos/2_retorno_por_regla_cedears.png)

En la prueba ciega las reglas activas ganaron en promedio entre **+3% y +6,5% neto por operación** (vendiendo a 60
ruedas), contra ~+2% de entrar cualquier día. Las grises no pasaron algún filtro (pocas operaciones, no significativas
o mal en selección).

<details>
<summary>Lo mismo en acciones argentinas (ninguna pasa)</summary>

![Retorno por regla en acciones](docs/graficos/2_retorno_por_regla_acciones.png)

</details>

### 3. No es suerte de un par de operaciones: toda la distribución se corre a la derecha

![Distribución de resultados](docs/graficos/3_distribucion_cedears.png)

Con una regla activa, ~72% de las señales terminaron ganando plata neta, contra ~59% de los días al azar, y la mediana
pasa de ~+4% a ~+9,5%. Pero ojo: **la cola izquierda sigue existiendo** (hay señales que pierden 20-30%). Por eso
existen el tope por título (`tamano.max_pct_por_titulo`) y los avisos de protección de ganancia.

### 4. La cuenta completa, honesta

![Resultado acumulado](docs/graficos/4_acumulado_cedears.png)

Las reglas ganan **más por operación**, pero aparecen pocas veces: la mayor parte del tiempo la plata quedaría quieta.
En un mercado que sube fuerte (como 2025-2026 para los CEDEARs en pesos), estar siempre invertido le gana a esperar
señales. El sistema sirve para **elegir cuándo y qué comprar con la plata que vas metiendo**, no para reemplazar estar
invertido.

### 5. Así se ve una señal en un gráfico

![Ejemplo de señales](docs/graficos/5_ejemplo_senales.png)

Triángulos verdes: días en que se disparó una regla activa (casi siempre con el RSI en sobreventa, < 30, o después de
una caída fuerte). La banda celeste es el **rango normal de la semana** (8 de cada 10 semanas el precio queda adentro),
que el sistema usa para avisarte cuando algo que tenés toca el techo o el piso.

### 6. Por qué las comisiones importan tanto

![Costos vs reglas](docs/graficos/6_costos_vs_reglas.png)

Con costo cero, 14 reglas en CEDEARs ganan plata; con el costo real de ida y vuelta (~2% entre comisión, derechos de
mercado, IVA y spread) quedan muchas menos, y después de pedir que le ganen al mercado en las dos partes quedan 4. El
sistema **lee tus comisiones reales** de tus operaciones en IOL cada semana y rehace el backtest con ellas.

### Regenerar los gráficos

```bash
python ciencia_datos.py                # docs/graficos/*.png
python ciencia_datos.py --ejemplo NVDA # elegir el título del gráfico 5
python estrategias.py --solo-ver       # tabla completa del backtest, sin guardar nada
```

Necesita `datos/historia.pkl`, que se crea solo la primera vez que el sistema corre con tus claves de IOL.

---

## Cómo está armado

```mermaid
flowchart LR
    CF["Bot de Telegram<br/>(Cloudflare Worker)<br/>bot/src/index.js"] -- "cada 15 min / 20:30<br/>dispara el workflow" --> GH
    GH["GitHub Actions<br/>.github/workflows/alertas.yml<br/>iol_alertas.py"] -- "alertas y avisos" --> TG((Telegram))
    GH -- "resumen diario y mensual" --> MAIL((Mail))
    GH -- "foto del sistema + gráficos<br/>(rama bot-estado)" --> CF
    CF -- "respuestas" --> TG
    GH <-- "cuenta, precios, historia" --> IOL[(API de IOL)]
    CF <-- "cuenta y precios en vivo" --> IOL
    CF -- "solo si ninguna plantilla sirve" --> GROQ[(Groq: IA)]
    GH -- "wallet/index.html cifrado" --> VC["Billetera web<br/>(Vercel)"]
    VC -- "abrir con usuario y contraseña o PIN" --> CF
```

| Parte | Dónde corre | Qué hace |
|---|---|---|
| **Sistema de alertas** (`iol_alertas.py` y módulos) | GitHub Actions (tu repo privado) | Revisa el mercado, calcula señales, manda alertas por Telegram (o mail si Telegram falla), resumen diario por mail, publica la "foto" para el bot. |
| **Bot** (`bot/src/index.js`) | Cloudflare Workers (gratis) | Contesta por Telegram con plantillas y datos en vivo de IOL; usa IA (Groq) solo de respaldo. Además es el **reloj**: sus crons disparan el workflow de GitHub. |
| **Puente** (rama `bot-estado`) | Tu repo privado | Cada corrida publica `estado.json` (señales, rangos, referencias) e `imgs/*.png` (gráficos). El bot los lee con un token de solo lectura. |
| **Billetera web** (`wallet.py`, `wallet_plantilla.html`) | Vercel (gratis), opcional | Página con todo tu historial: valor, ganancia, comparación contra caución/dólar/inflación, posiciones, señales, piloto y proyección. Se arma en cada corrida, **cifrada**; solo se abre con tu usuario y contraseña o PIN. |
| **Piloto automático** (`piloto.py`), opcional | GitHub Actions, en cada revisión | Opera solo con las señales del sistema y tus topes. Viene en **simulado**; real solo si vos lo activás. |

**¿Por qué el bot dispara a GitHub y no al revés?** El horario (`schedule`) de GitHub Actions es poco confiable (puede
atrasarse horas). Los crons de Cloudflare son puntuales. GitHub queda como respaldo: el resumen de la noche y un
**vigilante** cada hora que corre una revisión si el bot no lo hizo.

**Costo:** todo entra en los planes gratis (GitHub Actions 2.000 min/mes en repos privados, Cloudflare Workers, Groq,
Telegram, Gmail, Vercel Hobby).

---

## Instalación paso a paso (tu propio bot)

Tiempo: ~30 minutos. Necesitás una Mac o Linux (o WSL en Windows) solo para el paso 6; después todo corre en la nube.

### 0. Lo que vas a necesitar

| Cuenta | Para qué | Costo |
|---|---|---|
| [InvertirOnline](https://www.invertironline.com) con **API habilitada** | Leer tu cartera, precios e historia | Gratis (pedí que te habiliten el acceso a la API desde la web de IOL o por soporte) |
| [GitHub](https://github.com) | Correr el sistema cada 15 min | Gratis |
| [Cloudflare](https://dash.cloudflare.com/sign-up) | Hostear el bot | Gratis |
| [Telegram](https://telegram.org) | Alertas y bot | Gratis |
| [Groq](https://console.groq.com/keys) | IA de respaldo y resumen de noticias | Gratis |
| Gmail con verificación en 2 pasos | Resumen diario por mail (opcional) | Gratis |
| [Vercel](https://vercel.com/signup) | Billetera web (opcional) | Gratis (plan Hobby) |

Y en tu compu: `git`, `python3` (3.11+), `node` (20+) y la CLI de GitHub [`gh`](https://cli.github.com) (`gh auth login`).

### 1. Hacé tu copia **privada**

> 🔒 **Tiene que ser privada.** El sistema guarda en el repo tus alertas, depósitos y el valor de tu cartera
> (`registro/`, rama `bot-estado`). Un fork público expondría esos datos. (GitHub no deja que un fork de un repo público
> sea privado, por eso se hace como copia).

Con el botón **Use this template → Create a new repository → Private**, o desde la terminal:

```bash
gh repo create mi-iol-alertas --private --clone --template theotrosman/iol-alertas-bot
```

Si no aparece la opción de template, alternativa manual:

```bash
git clone https://github.com/theotrosman/iol-alertas-bot mi-iol-alertas && cd mi-iol-alertas && rm -rf .git && git init -b main && git add -A && git commit -m "Mi copia" && gh repo create mi-iol-alertas --private --source . --push
```

### 2. Creá el bot de Telegram

1. En Telegram, abrí [@BotFather](https://t.me/BotFather) → `/newbot` → elegí nombre y usuario.
2. Copiá el **token** que te da (`123456:ABC...`).
3. Abrí tu bot nuevo y mandale cualquier mensaje ("hola"): así el instalador encuentra tu chat.

### 3. Sacá las otras claves

- **Groq:** https://console.groq.com/keys → *Create API Key*.
- **Gmail (opcional):** https://myaccount.google.com/apppasswords → creá una contraseña de aplicación (16 letras).
- **Token de GitHub para el bot:** https://github.com/settings/personal-access-tokens/new (*fine-grained*)
  - *Repository access:* **Only select repositories** → tu `mi-iol-alertas`.
  - *Permissions:* **Contents: Read-only** y **Actions: Read and write**.

### 4. Completá tu `.env`

```bash
cd mi-iol-alertas
cp .env.example .env
```

Abrí `.env` y completá `IOL_USER`, `IOL_PASS`, `TELEGRAM_BOT_TOKEN`, `GROQ_API_KEY`, `GITHUB_TOKEN` y, si querés mail,
`SMTP_USER`, `SMTP_PASS`, `EMAIL_TO`. Dejá vacíos `TELEGRAM_CHAT_ID`, `WEBHOOK_SECRET` y `DIARIO_CLAVE`: se completan
solos. `.env` está en `.gitignore`: **nunca** se sube.

### 5. Ajustá `config.json` a tu gusto (opcional)

Lo más importante: `comisiones` (se auto-actualizan con tus operaciones reales), `tamano.max_pct_por_titulo`,
`filtros.solo_vender_en_ganancia`, la lista `cedears` y `noticias.alias`. Ver [Configuración](#configuración).

### 6. Publicá el bot y cargá todo en GitHub (un solo comando)

```bash
cd bot && npm install && ./configurar.sh
```

Esto, en orden:
1. Revisa tu `.env` y genera `WEBHOOK_SECRET` y `DIARIO_CLAVE`.
2. Encuentra tu `TELEGRAM_CHAT_ID` (por eso le mandaste "hola").
3. Te pide entrar a Cloudflare (se abre el navegador).
4. Crea la memoria del bot (KV `MEMORIA`).
5. Publica el bot en `https://iol-alertas-bot.<tu-cuenta>.workers.dev` y carga sus secretos en Cloudflare
   (`ALLOWED_CHAT_ID` = tu chat: **el bot no le contesta a nadie más**).
6. Conecta Telegram con el bot y carga en tu repo de GitHub los **secrets** (`IOL_USER`, `IOL_PASS`, `SMTP_*`,
   `EMAIL_TO`, `GROQ_API_KEY`, `TELEGRAM_*`, `DIARIO_CLAVE`) y las **variables** `BOT_URL` y `KV_MEMORIA_ID`.

Se puede correr las veces que quieras: lo que ya está hecho, lo saltea.

### 7. (Opcional) Que el bot se publique solo cuando cambie el código

En Cloudflare → *My Profile → API Tokens → Create Token* → plantilla **Edit Cloudflare Workers**. Guardalo como secret
`CLOUDFLARE_API_TOKEN` en GitHub:

```bash
gh secret set CLOUDFLARE_API_TOKEN
```

Desde ahí, cada push que toque `bot/` corre las pruebas y, si pasan, publica el bot (`publicar-bot.yml`).

### 8. Probalo

1. GitHub → tu repo → **Actions** → *Alertas IOL* → **Run workflow** → modo `prueba`. Todo llega marcado `[PRUEBA]`.
2. En Telegram preguntale al bot: *¿cómo vengo?*, `/recomendar`, `/accion GGAL`.
3. Modo `simular`: te manda una alerta de cada tipo para ver cómo se ven.

Listo: desde el próximo día hábil corre solo de lunes a viernes, de 10 a 19.

### 9. (Opcional) Billetera web

Una página con todo tu historial, publicada en Vercel y cifrada: sin tu usuario y contraseña (o el PIN) es ilegible.
Hacelo **después** del paso 6 (el bot tiene que estar publicado).

1. Creá la llave. Te pide un usuario y una contraseña (los que vas a usar para entrar a la billetera, no los de IOL) y
   un PIN de 6 dígitos:

   ```bash
   pip install -r requirements.txt
   BOT_URL=$(gh variable get BOT_URL) python wallet.py --crear-llave
   ```

   Queda `wallet/llave.json` (se sube al repo: la parte privada va cerrada con una llave que solo tiene tu bot) y un
   archivo local en `datos/` que **no** se sube.
2. Subí la llave: `git add wallet/llave.json && git commit -m "Llave de la billetera" && git push`. Si hiciste el
   paso 7, el bot se vuelve a publicar solo con la llave pública; si no, corré otra vez `cd bot && ./configurar.sh`.
3. Registrá la billetera en el bot (una sola vez): `BOT_URL=$(gh variable get BOT_URL) python wallet.py --registrar`.
4. En Vercel: **Add New → Project** → importá tu repo privado → **Deploy**. No hay que configurar nada: `vercel.json`
   ya le dice que sirva la carpeta `wallet/` y que no despliegue la rama `bot-estado`.

Desde la próxima revisión, `alertas.yml` arma `wallet/index.html` con tus datos y Vercel lo publica. Ver
[Billetera web](#billetera-web).

### Correrlo en tu compu (sin GitHub)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python iol_alertas.py --forzar --prueba   # una revisión de prueba (lee .env)
./instalar.sh                                       # Mac: lo programa cada 15 min con launchd
```

---

## Privacidad: qué datos tuyos se guardan y dónde

| Dato | Dónde queda | Quién lo ve |
|---|---|---|
| Usuario y clave de IOL, tokens | Secrets de **tu** GitHub y **tu** Cloudflare; `.env` en tu compu | Solo vos (los secrets no se pueden leer, solo usar) |
| Alertas enviadas, depósitos, valor diario de la cartera | `registro/*.csv` en **tu repo privado** | Vos y quien invites al repo |
| Foto del sistema (cartera, señales) y gráficos | Rama `bot-estado` de **tu repo privado** (se pisa en cada corrida, sin historial) | Vos y el bot (token de solo lectura) |
| Caché de precios, backtest, sesión | Caché de GitHub Actions / memoria KV de Cloudflare | Solo vos |
| Conversación con el bot | KV de Cloudflare (memoria corta) y Groq (solo si ninguna plantilla sirve) | Vos; Groq procesa el texto de esa pregunta |
| Billetera web | `wallet/index.html` en **tu repo privado** y en Vercel, **cifrado** (AES-256-GCM + RSA-OAEP) | Cualquiera puede bajar el archivo, pero solo se abre con tu usuario y contraseña o PIN. La contraseña y el PIN no se guardan en ningún lado: el bot guarda solo sus huellas y bloquea después de 3 intentos fallidos por hora. |

Este repo público **no tiene ningún dato personal**: `registro/` viene vacío (solo encabezados), `config.json` no tiene
URLs ni cuentas, `wallet/` trae solo una página de espera (sin llave) y `bot/wrangler.toml` toma tu repo, tu memoria y
la llave pública de la billetera al publicar.

Si alguna vez subiste algo por error: cambiá esa clave (IOL, Telegram con `/revoke` en BotFather, GitHub, Groq) y
borrá el historial; con cambiar la clave alcanza para que deje de servir.

---

## Configuración

Todo está en `config.json`; cada sección tiene una `_nota` que la explica.

| Sección | Para qué |
|---|---|
| `comisiones` | Comisión, derechos de mercado e IVA. Con `auto_actualizar` se recalculan cada semana con tus operaciones reales. |
| `realismo` | Deslizamiento, spread máximo, volumen mínimo, horizontes del backtest, `corte_seleccion` (selección vs prueba ciega), mínimos de operaciones y t. |
| `filtros` | Ganancia neta mínima para avisar compras/ventas; `solo_vender_en_ganancia` (nunca sugiere vender en pérdida). |
| `tamano` | Tope de la cuenta por título; `solo_alcanzables` (no te avisa lo que no podés comprar). |
| `cedears` | Lista base de CEDEARs a mirar (además se suman solos los 100 con más volumen). |
| `rotacion`, `depositos`, `proteccion_ganancia`, `freno`, `balances`, `rango` | Avisos extra: pasar algo en ganancia a otra compra, qué comprar cuando entra plata, si devolvés ganancia, si operás de más, balances próximos, rango normal de la semana. |
| `objetivos_por_accion`, `objetivos_precio` | Tus objetivos manuales por título. |
| `noticias` | Noticias del resumen diario y alias de búsqueda por título. |
| `reglas_reales` | Apaga sola una regla si con alertas reales viene perdiendo. |
| `piloto` | Piloto automático: modo por defecto (`simulado`), capital ficticio, topes por título y por día, monto mínimo, grupos donde compra, freno semanal, `pedir_real_el` (ese día te pregunta con un botón si pasa a real). Ver [Piloto automático](#piloto-automático). |
| `aportes_iniciales` | Opcional: lo que ya tenías puesto al arrancar el registro (`{"monto": …, "hasta": "AAAA-MM-DD"}`). Con eso, lo depositado = ese monto + `registro/depositos.csv`; sin eso, se calcula con la caja. |

**Variables de GitHub** (Settings → Secrets and variables → Actions → *Variables*): `BOT_URL` (la URL de tu Worker) y
`KV_MEMORIA_ID` (ID de la memoria del bot). Las deja `configurar.sh`.

---

## El día a día (hora argentina, lunes a viernes)

| Hora | Quién la arranca | Modo | Qué hace |
|---|---|---|---|
| 8:00 a 9:30, cada media hora | bot | `premercado` | Solo detecta si entró plata y te avisa qué podrías comprar en la apertura. |
| 10:00 a 18:45, cada 15 min | bot | `normal` | Revisión completa (si el mercado está operando). |
| 11:23 a 17:23, cada hora | GitHub | vigilante | Si no hubo revisión en la última hora, corre una. |
| 20:30 (todos los días) | bot + GitHub de respaldo | `diario` | Resumen diario por mail con gráficos y tabla de lo que tenés (el día 1 también el mensual, con gráficos por mail y Telegram; los viernes, semanal con gráfico por Telegram). |

### Qué pasa en una revisión `normal`
1. Chequea la salud del bot y avisa por Telegram si algo falla.
2. Baja la historia diaria de ~160 títulos (caché diaria) y la vela de hoy con precios en vivo.
3. Carga el **backtest** (se recalcula cada 7 días) y las reglas activas por grupo.
4. Evalúa cada título: señales de **compra** (solo reglas que pasaron el backtest, disparadas **hoy**, sin haber subido
   más de 3% desde la señal, spread ≤ 2%, volumen mínimo) y de **venta** (reglas de venta, take-profit, balances próximos).
5. Detecta depósitos y ventas nuevas → te dice **qué comprar con esa plata**.
6. Avisos sobre lo que tenés: rango normal, objetivos, protección de ganancia, freno si operás de más, **rotación**.
7. Manda las alertas nuevas (Telegram; mail si Telegram falla) y las registra en `registro/alertas.csv`.
8. Dibuja los gráficos y exporta la foto para el bot.

### Decisiones de diseño
- Cada respuesta y alerta cierra con **"Mi lectura:"** una acción clara (comprá / esperá / no la compraría / mantenela /
  vendé), basada solo en las reglas probadas y los datos.
- **Comprar bajo:** no se recomienda lo que ya subió >3% desde la señal ni lo que hoy sube >5%.
- **Una señal vale solo el día que se dispara**, igual que en el backtest.
- **Balances:** si la empresa presenta resultados en ≤7 días, la lectura pasa a "esperá" o "vendé antes".
- **Precios exactos:** con el mercado cerrado nunca se usan puntas viejas colgadas.
- `decisiones.py` cruza cada alerta con tus operaciones reales: sabe si la seguiste, si no, o si operaste por tu cuenta,
  y `reglas_reales` apaga una regla que en la vida real pierde.

---

## El bot de Telegram

- **Plantillas sin IA** para casi todo: cartera (`/estado`), plata, señales (`/recomendar`), una acción (`/accion X`),
  "si meto 200usd", noticias. Solo si nada encaja contesta la IA (Groq, varios modelos con límite de tiempo).
- **Comandos:** `/estado /recomendar /senales /accion /meto /plata /noticias /dolar /avisame /avisos /historial /hoy
  /ranking /semana /evolucion /piloto /pausar /seguir /nomolestar /molestar /salud /olvidar /ayuda` (el menú de
  Telegram se carga solo).
  - `/hoy`: cuánto se mueve hoy la cartera y cada título (variación del día de IOL), en plata y en %.
  - `/ranking`: lo que tenés de la que más gana a la que más pierde, con su peso en la cuenta; avisa si alguna pasa el
    tope del 20%. También con "cuál me gana más".
  - `/semana`: el gráfico y el resumen de la semana hasta el último cierre (también "cómo vengo esta semana").
  - `/evolucion`: el gráfico "Tu plata" (contra caución, dólar MEP e inflación) y el día por día.
  - `/piloto`: cómo va el piloto automático y botones para cambiar de modo; `/pausar` y `/seguir` lo frenan y lo
    reanudan. También entiende "no compres AMD", "comprá AMD 50000" o "vendé la mitad de YPFD" (siempre te pide
    confirmación antes de mandar una orden).
  - `/nomolestar on` / `off` (o `/molestar`): deja de mandarte mensajes solo (los mails siguen) y te junta lo pendiente
    para cuando vuelvas. También desde Actions → *No molestar*.
- **Botones** en las alertas: "Cómo viene / Noticias / Qué dice el sistema" y, en compras, "Sugerime otra opción".
- **Solo te contesta a vos** (`ALLOWED_CHAT_ID`). Las rutas internas (`/diario`, `/salud?completo=1`, `/setup`) piden
  la clave (`DIARIO_CLAVE` / `WEBHOOK_SECRET`).
- **Memoria (KV `MEMORIA`):** conversación corta, avisos de precio, decisiones, sesión de IOL.

---

## Billetera web

`wallet.py` junta todo en un solo archivo, `wallet/index.html`, y lo cifra. Se rearma al final de cada revisión
(`alertas.yml`) y Vercel lo publica tal cual. Muestra:

- **Valor, ganancia total, hoy, realizado y depositado.** La **ganancia total** es *valor de la cuenta − plata que
  pusiste*: ya incluye lo que ganaste o perdiste con lo vendido (esa plata quedó en la cuenta), así que no hay que
  sumarle el realizado. Debajo se desglosa: lo vendido y lo que tenés hoy.
- **Contra caución, dólar MEP e inflación:** qué tendrías si cada peso que depositaste, el mismo día, hubiera ido a
  caución, a dólar MEP o hubiera seguido a la inflación. Los depósitos del día cuentan en los dos lados.
- Comisiones, plata disponible, el bonsái de salud de la cuenta, posiciones, señales, noticias, el piloto y la tabla
  día por día. El **proyector** muestra cómo podría estar la cuenta en 1 semana a 1 año (`proyeccion.py`), con un rango
  pesimista/optimista; cada mes compara lo proyectado con lo que pasó y se recalibra solo.

**Cómo está protegida.** `python wallet.py --crear-llave` crea un par de llaves: la pública solo sirve para cerrar (la usa
GitHub cada día) y la privada queda cerrada con una llave al azar que solo tiene tu bot. Al abrir la página, el bot
entrega esa llave si le das el usuario y la contraseña o el PIN (máximo 3 intentos fallidos por hora cada uno). Sin el
bot el archivo es ilegible y no se pueden probar contraseñas por fuerza bruta. Vercel sirve la página con `noindex` y
sin caché.

Sin `wallet/llave.json` no hace nada: el workflow sigue igual y la página de espera queda como está.

---

## Piloto automático

`piloto.py` opera solo con las señales del sistema, en cada revisión con el mercado abierto. Es **opcional** y arranca
en **simulado**: opera con plata ficticia (`piloto.capital_simulado`) y precios reales, para ver si le gana a no hacer
nada, sin mandar órdenes.

- **Vende** lo que tiene señal de venta o llegó a su objetivo, **solo si gana neto de comisiones**. Nunca vende en
  pérdida por su cuenta.
- **Compra** solo con reglas que pasaron el backtest con prueba ciega, con orden límite a la punta vendedora (nunca "a
  mercado") y sin perseguir lo que ya subió más de 3% desde la señal.
- **Topes:** % de la cuenta por título, máximo de compras y de órdenes por día, monto mínimo por orden, máximo por
  sector, y un freno que lo pausa solo si la cuenta cae `freno_semana_pct` en una semana.
- **Aprende de lo que pasa:** si una regla cierra varias operaciones y en promedio pierde, deja de usarla y te avisa.
  `piloto_historia.py` lo entrena con el pasado (walk-forward, nunca usa el futuro) y `validacion.py` mide con datos que
  no vio si un filtro extra (Lasso) mejora las señales.

**Modos** (`/piloto` en Telegram): `apagado`, `simulado` y `real`. Pasar a real **solo lo podés hacer vos**, y el bot
no lo deja si la API de órdenes de IOL no se validó antes (se valida sola en simulado, sin operar). Usa la API nueva
de órdenes de IOL (`api.iolinversiones.com`) con clave de idempotencia: una orden reintentada no se duplica.
`/pausar` frena todo lo automático al instante.

> ⚠️ Con el piloto en real, el sistema **manda órdenes con tu plata**. Dejalo un tiempo en simulado, mirá cómo le va
> en `/piloto` y en la billetera, y recién ahí decidí.

---

## Archivos

| Archivo | Qué tiene |
|---|---|
| `iol_alertas.py` | Programa principal: revisión, alertas, depósitos, resumen diario, foto del bot, modos (`--diario`, `--premercado`, `--simular`, `--graficos`…). |
| `iol_cliente.py` | Cliente mínimo de la API de IOL (token, consultas, cotización con puntas). |
| `piloto.py`, `piloto_historia.py`, `validacion.py` | Piloto automático, su entrenamiento con el pasado y la validación de sus señales. |
| `wallet.py`, `wallet_plantilla.html`, `wallet/`, `vercel.json` | Billetera web: arma y cifra `wallet/index.html`; Vercel sirve `wallet/`. |
| `proyeccion.py` | Proyección de la cuenta (1 semana a 1 año) y su recalibración mensual. |
| `estrategias.py` | Indicadores, reglas de compra/venta, backtest con prueba ciega. |
| `ciencia_datos.py` | Los gráficos de este README (`docs/graficos/`). |
| `modelo.py` | Descarga de historia diaria (caché y corrección de splits) y universo de acciones argentinas. |
| `diario.py` | Resumen diario/mensual/semanal: resultado realizado (FIFO), valor de la cartera, HTML del mail. |
| `graficos.py` | Gráficos del mail y del bot: "Tu plata" (contra caución, dólar e inflación), día por día, la semana, torta de la cartera, cada acción (máx/mín, promedio de 20 ruedas), ventas (con % y días), ganancia vendida y total. Cada uno lleva debajo del título una línea con lo importante. |
| `referencias.py` | Dólar MEP, caución, inflación: para comparar tus resultados. |
| `noticias.py`, `balances.py` | Noticias y calendario de balances. |
| `consejos.py`, `medicion.py`, `frases.py`, `decisiones.py` | Consejos del resumen, medición de alertas reales, frase del día, qué hiciste con cada alerta. |
| `telegram.py` | Envío directo a Telegram. |
| `config.json` | Toda la configuración. |
| `registro/` | Tus alertas, depósitos y valor diario (vacío en este repo; se llena en tu copia privada). |
| `bot/src/index.js`, `bot/wrangler.toml`, `bot/configurar.sh` | El bot, su configuración de Cloudflare y el instalador. |
| `pruebas.py`, `test_pruebas.py`, `bot/test/bot.test.mjs` | Pruebas (datos de ejemplo, sin tocar IOL ni mandar nada). |
| `pyproject.toml`, `requirements-dev.txt` | Configuración de `pytest`, `ruff` y `mypy`, y sus dependencias. |
| `correr.sh`, `instalar.sh`, `aviso_basico.py` | Para correrlo en una Mac sin GitHub Actions. |

### Workflows

| Workflow | Cuándo | Qué hace |
|---|---|---|
| `alertas.yml` | dispatch del bot, crons de respaldo, a mano | Corre `iol_alertas.py` según `modo`; publica la foto en `bot-estado`; arma la billetera y guarda `registro/` y `wallet/`. Si el repo no tiene secretos, no hace nada. |
| `publicar-bot.yml` | push en `bot/**` o `wallet/llave.json`, o a mano | Pruebas del bot y, si pasan, `wrangler deploy` (toma tu repo, `KV_MEMORIA_ID` y la llave pública de la billetera solos). |
| `pruebas.yml` | cada push y pull request | Pruebas del bot, `ruff`, `mypy` (informativo) y `pytest`; si falla algo, avisa por Telegram. |
| `nomolestar.yml` | a mano | Prende o apaga el "no molestar" del bot sin escribirle. |

**Modos de `alertas.yml`** (Actions → Alertas IOL → Run workflow): `normal`, `premercado`, `diario`, `prueba`,
`diario-prueba`, `mensual-prueba`, `resumen`, `mail`, `medir`, `simular`, `graficos`, `backtest-ver`, `cedears-ver`.

### Pruebas

```bash
node --test bot/test/bot.test.mjs                      # bot
pip install -r requirements-dev.txt && pytest -q       # sistema de alertas
ruff check .                                           # estilo y errores comunes
```

### Límites conocidos
- **Minutos de GitHub Actions** (repo privado, 2.000/mes gratis): una revisión tarda ~2 min. Mirá el consumo en
  Settings → Billing; si hace falta, bajá la frecuencia o la cantidad de CEDEARs.
- **Groq gratis** tiene límites por minuto y por día; casi todo funciona sin IA igual.
- **Feriados:** el bot usa un horario fijo; Python sí detecta si el mercado opera.
- **Depósitos en dólares** no se detectan (solo pesos).
- **Piloto automático:** opera con reglas que anduvieron en el pasado; eso no garantiza nada. En real, los topes y el
  freno limitan cuánto puede perder, pero no lo evitan.

## Licencia

[MIT](LICENSE). Usalo, modificalo y compartilo; sin garantías de ningún tipo.
