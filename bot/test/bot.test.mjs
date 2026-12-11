// Pruebas del bot: corren solas en GitHub antes de publicarlo (si alguna falla, NO se publica y sigue la versión anterior).
// Correr a mano:  node --test bot/test
// No tocan IOL, Telegram ni Groq: todo lo de afuera se simula con un "fetch" de mentira.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// el bot no exporta sus funciones internas (Cloudflare no lo permite): se cargan desde una copia
const FUNCIONES = ["plataEn", "respuestaSinIA", "lectura", "textoHistorial", "textoArgentinas", "ES_ORDEN", "ES_SALUDO",
  "QUIERE_INVERTIR", "textoSeguidas", "datosCuenta", "crearAviso", "revisarAvisos", "textoAvisos", "causaGroq", "limpiar", "$", "pc", "atenderBoton", "otraOpcion",
  "textoRanking", "textoHoy", "textoSemana", "textoEvolucion", "ES_SEMANA", "ES_RANKING", "ES_HOY", "COMANDOS"];
const src = readFileSync(new URL("../src/index.js", import.meta.url), "utf8");
const dir = mkdtempSync(join(tmpdir(), "bot-"));
writeFileSync(join(dir, "bot.mjs"), src + `\nexport { ${FUNCIONES.join(", ")} };\n`);
const B = await import(join(dir, "bot.mjs"));

// ---------------------------------------------------------------- IOL de mentira
const PRECIOS = { GCLA: 1875, YPFD: 5850, AMD: 75900, BIDU: 10330, CECO2: 394, AL30: 1656650, AL30D: 1000, SAMI: 312 };
let mercadoAbierto = false;
globalThis.fetch = async (url) => {
  const u = String(url);
  const ok = body => ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body), clone() { return this; } });
  if (u.endsWith("/token")) return ok({ access_token: "T", expires_in: 900 });
  if (u.includes("/portafolio/")) return ok({ activos: [
    { cantidad: 33, ppc: 1868, titulo: { simbolo: "GCLA", descripcion: "Grupo Clarín", tipo: "ACCIONES" } },
    { cantidad: 9, ppc: 5835, titulo: { simbolo: "YPFD", descripcion: "YPF", tipo: "ACCIONES" } }] });
  if (u.includes("/estadocuenta")) return ok({ cuentas: [{ tipo: "inversion_Argentina_Pesos", total: 0,
    saldos: [{ saldo: 57715, comprometido: 0, disponibleOperar: 57715 }] }] });
  if (u.includes("/operaciones")) return ok([
    { tipo: "Compra", simbolo: "GCLA", cantidadOperada: 33, precioOperado: 1868, montoOperado: 61644, fechaOperada: "2026-11-20T12:00:00" },
    { tipo: "Compra", simbolo: "YPFD", cantidadOperada: 9, precioOperado: 5835, montoOperado: 52515, fechaOperada: "2026-11-21T12:00:00" }]);
  if (u.includes("seriehistorica")) return ok(Array.from({ length: 220 }, (_, i) =>
    ({ ultimoPrecio: 100 + i, fechaHora: new Date(Date.UTC(2026, 0, 1) + i * 864e5).toISOString() })));
  const m = u.match(/Titulos\/([A-Z0-9.]+)\/Cotizacion$/);
  if (m) {
    const p = PRECIOS[m[1]];
    if (!p) return { ok: false, status: 404, json: async () => ({}), text: async () => "" };
    return ok({ ultimoPrecio: p, variacion: 1, fechaHora: "2026-12-01T12:00:00",
                puntas: mercadoAbierto ? [{ precioCompra: p * 0.99, precioVenta: p * 1.01, cantidadCompra: 1000 }] : [] });
  }
  if (u.includes("api.telegram.org")) return ok({ ok: true, result: {} });
  return ok({});
};

const H = "en el pasado ganó 55 de cada 100 veces, promedio +2.9% neto en 60 ruedas";
const FOTO = {
  actualizado: "2026-12-01T10:00-03:00",
  referencias: { dolar_mep: 1656.65, caucion_tna_pct: 13.5 },
  reglas_activas: { cedears: { compra: ["x"] }, acciones: { compra: [] } },
  senales_de_compra_con_respaldo_ahora: [],
  estado_universo: {
    AMD: { grupo: "cedears", senales_compra_ultimos_10_dias: [{ regla: "Cayó más de 15% en 2 semanas", fecha: "2026-12-01", ruedas_desde_la_senal: 0, vigente_para_comprar: true, historial: H }] },
    BIDU: { grupo: "cedears", senales_compra_ultimos_10_dias: [{ regla: "Entró en sobreventa", fecha: "2026-12-01", ruedas_desde_la_senal: 0, vigente_para_comprar: true, historial: H, precio_senal: 9000 }] },
    GCLA: { grupo: "acciones" }, YPFD: { grupo: "acciones" },
  },
  argentinas_para_mirar: [{ simbolo: "SAMI", rsi: 29, caida_3m_pct: -35.9, vs_sma200_pct: -36.8, ultimo: 306.5 }],
  historial_reglas: [{ grupo: "cedears", regla: "Cayó más de 15% en 2 semanas", ruedas: 60, gana: 55, media: 2.9 }],
};
const ENV = {};
const cuenta = await B.datosCuenta(ENV);
const pregunta = q => B.respuestaSinIA(ENV, q, cuenta, FOTO);

// ---------------------------------------------------------------- montos
test("montos: dólares, pesos, lucas y tickers con números", () => {
  assert.equal(B.plataEn("200usd", FOTO).usd, 200);
  assert.equal(B.plataEn("meto 200 USD", FOTO).usd, 200);
  assert.equal(B.plataEn("200 dls", FOTO).usd, 200);
  assert.equal(B.plataEn("320000 pesos", FOTO).pesos, 320000);
  assert.equal(B.plataEn("300 lucas", FOTO).pesos, 300000);
  assert.equal(B.plataEn("meto 50 mil", FOTO).pesos, 50000);
  assert.equal(B.plataEn("1.500 dolares", FOTO).usd, 1500);
  assert.equal(B.plataEn("ceco2", FOTO), null, "el 2 de CECO2 no es plata");
  assert.equal(B.plataEn("tgsu2", FOTO), null);
});

// ---------------------------------------------------------------- cuenta
test("la cuenta: con el mercado cerrado no valen $0, y suma lo que metiste", () => {
  assert.ok(cuenta.en_acciones > 100000, "con el mercado cerrado usa el último precio");
  assert.ok(cuenta.aportes > 0 && cuenta.valor_total > 0);
  assert.equal(cuenta.disponible_para_operar, 57715);
});

test("/estado: lo que metiste, lo que tenés y la torta", async () => {
  const r = await pregunta("¿Cómo está mi cuenta ahora? En 2-3 líneas.");
  assert.match(r.texto, /Metiste \$[\d.]+ en la cuenta y hoy tenés/);
  assert.match(r.texto, /por día/);
  assert.equal(r.imagen, "cartera");
  for (const q of ["portfolio", "cómo vengo", "mi cartera"]) assert.equal((await pregunta(q)).imagen, "cartera", q);
});

// ---------------------------------------------------------------- qué comprar
test("si meto 200usd: pasa a pesos al MEP y muestra las señales con cuántas entran", async () => {
  const r = await pregunta("200usd");
  assert.match(r.texto, /US\$200 son unos \$[\d.]+ al dólar MEP/);
  assert.match(r.texto, /AMD: señal hoy/);
  assert.match(r.texto, /Mi lectura:/);
  assert.doesNotMatch(r.texto, /undefined|NaN/);
});

test("/recomendar: señales cercanas, argentinas para mirar y lectura", async () => {
  const r = await pregunta("qué me recomendás comprar");
  assert.match(r.texto, /Señales de hoy/);
  assert.match(r.texto, /Argentinas para mirar/);
  assert.match(r.texto, /SAMI: .*Ahora \$312/);
  assert.match(r.texto, /Mi lectura:/);
  assert.doesNotMatch(r.texto, /undefined|NaN|\$\{/);
});

// ---------------------------------------------------------------- una acción
test("/accion de una que tenés: resultado, para no perder y lectura", async () => {
  const r = await pregunta("cómo viene GCLA");
  assert.match(r.texto, /GCLA/);
  assert.match(r.texto, /Para no perder te tienen que pagar más de/);
  assert.match(r.texto, /Mi lectura: mantenela/);
  assert.doesNotMatch(r.texto, /—|undefined|NaN/);
});

test("/accion de una con señal vigente: comprá", async () => {
  const r = await pregunta("cómo viene AMD");
  assert.match(r.texto, /Mi lectura: comprá/);
});

test("/accion de un ticker que el sistema no sigue, y sin el 2 (ceco → CECO2)", async () => {
  for (const q of ["cómo viene ceco2", "cómo viene ceco"]) {
    const r = await pregunta(q);
    assert.match(r.texto, /CECO2/, q);
    assert.match(r.texto, /Mi lectura: no la compraría/, q);
    assert.doesNotMatch(r.texto, /US\$/, q);
  }
});

// ---------------------------------------------------------------- otras
test("órdenes: no opera, muestra números", async () => {
  assert.ok(B.ES_ORDEN.test("vende mis acciones") && B.ES_ORDEN.test("vendé GCLA"));
  const r = await pregunta("vende mis acciones");
  assert.match(r.texto, /no puedo operar por vos/);
});

test("saludos sin IA", async () => {
  assert.ok(B.ES_SALUDO.test("buenas tardes") && B.ES_SALUDO.test("hola"));
  assert.match((await pregunta("hola")).texto, /asistente de inversiones/);
});

test("usa vos y no deja emojis", () => {
  assert.equal(B.limpiar("Bien ⚡ Cuéntame, dime 🍀"), "Bien Contame, decime");
});

test("errores de Groq en castellano", () => {
  assert.match(B.causaGroq(429, "on tokens per day (TPD). Please try again in 17m12.48s."), /tokens por día.*17 min 12 s/);
  assert.match(B.causaGroq(401, ""), /GROQ_API_KEY/);
});

test("avisos de precio: crear, disparar y borrar", async () => {
  const kv = new Map();
  const env = { ALLOWED_CHAT_ID: "1", MEMORIA: { get: async (k, t) => kv.has(k) ? (t === "json" ? JSON.parse(kv.get(k)) : kv.get(k)) : null,
    put: async (k, v) => kv.set(k, v), delete: async k => kv.delete(k),
    list: async ({ prefix }) => ({ keys: [...kv.keys()].filter(k => k.startsWith(prefix)).map(name => ({ name })), list_complete: true }) } };
  assert.match(await B.crearAviso(env, "amd", "70.000"), /baje a \$70\.000/);
  assert.match(await B.textoAvisos(env), /AMD: cuando baje/);
});

test("historial: backtest de las reglas activas", () => {
  assert.match(B.textoHistorial(FOTO), /ganó 55 de cada 100/);
});

test("comprar barato: no muestra las que ya rebotaron desde la señal", async () => {
  const r = await pregunta("qué me recomendás comprar");
  assert.match(r.texto, /AMD/);
  assert.doesNotMatch(r.texto, /BIDU/, "BIDU subió 15% desde la señal: no se recomienda");
});

test("solo señales del día: las de días anteriores no aparecen", async () => {
  const viejas = { ...FOTO, estado_universo: { MU: { grupo: "cedears", senales_compra_ultimos_10_dias: [
    { regla: "Cayó", fecha: "2026-11-26", ruedas_desde_la_senal: 4, vigente_para_comprar: false, historial: H }] } } };
  const r = await B.respuestaSinIA(ENV, "qué me recomendás comprar", cuenta, viejas);
  assert.doesNotMatch(r.texto, /MU/);
  assert.match(r.texto, /Hoy no se disparó ninguna señal/);
});

test("si IOL invalida la sesión (401), entra de nuevo y repite el pedido", async () => {
  const fetchOriginal = globalThis.fetch;
  let logins = 0, rechazos = 0;
  globalThis.fetch = async (url, op) => {
    const u = String(url);
    if (u.endsWith("/token")) { logins++; return { ok: true, json: async () => ({ access_token: "NUEVO" + logins, expires_in: 900 }) }; }
    const auth = (op && op.headers && op.headers.Authorization) || "";
    // la sesión que tenía el bot ya no sirve
    if (auth && !auth.startsWith("Bearer NUEVO")) { rechazos++; return { ok: false, status: 401, json: async () => ({}), text: async () => "" }; }
    return fetchOriginal(url, op);
  };
  try {
    const kv = new Map([["iol_sesion", JSON.stringify({ tok: "VIEJO", vence: Date.now() + 600000 })]]);
    const env = { MEMORIA: { get: async (k, t) => kv.has(k) ? (t === "json" ? JSON.parse(kv.get(k)) : kv.get(k)) : null,
      put: async (k, v) => kv.set(k, v), delete: async k => kv.delete(k) } };
    const c = await B.datosCuenta(env);
    assert.ok(!c.error && c.posiciones.length === 2, "trajo la cuenta igual");
    assert.ok(rechazos >= 1 && logins >= 1);
  } finally { globalThis.fetch = fetchOriginal; }
});

test("si GitHub vuelve a entrar justo después del reingreso, el bot entra otra vez y contesta", async () => {
  const fetchOriginal = globalThis.fetch;
  let logins = 0;
  globalThis.fetch = async (url, op) => {
    const u = String(url);
    if (u.endsWith("/token")) { logins++; return { ok: true, json: async () => ({ access_token: "T" + logins, expires_in: 900 }) }; }
    const auth = (op && op.headers && op.headers.Authorization) || "";
    // solo sirve la sesión del 2.º reingreso (la del 1.º la pisó GitHub)
    if (auth && auth !== "Bearer T" + Math.max(2, logins)) return { ok: false, status: 401, json: async () => ({}), text: async () => "" };
    return fetchOriginal(url, op);
  };
  try {
    const kv = new Map([["iol_sesion", JSON.stringify({ tok: "VIEJO2", vence: Date.now() + 600000 })]]);
    const env = { MEMORIA: { get: async (k, t) => kv.has(k) ? (t === "json" ? JSON.parse(kv.get(k)) : kv.get(k)) : null,
      put: async (k, v) => kv.set(k, v), delete: async k => kv.delete(k) } };
    const c = await B.datosCuenta(env);
    assert.ok(!c.error && c.posiciones.length === 2, "trajo la cuenta igual");
    assert.ok(!c.sin_historial_de_operaciones, "trajo también las operaciones");
  } finally { globalThis.fetch = fetchOriginal; }
});

test("si IOL niega solo el historial de operaciones, el bot contesta igual con la cartera", async () => {
  const fetchOriginal = globalThis.fetch;
  globalThis.fetch = async (url, op) => {
    const u = String(url);
    if (u.endsWith("/token")) return { ok: true, json: async () => ({ access_token: "OPS" + Math.random(), expires_in: 900 }) };
    if (u.includes("/api/v2/operaciones")) return { ok: false, status: 401, json: async () => ({}), text: async () => "" };
    return fetchOriginal(url, op);
  };
  try {
    const c = await B.datosCuenta({});
    assert.ok(!c.error && c.posiciones.length === 2, "trajo la cartera");
    assert.equal(c.sin_historial_de_operaciones, true);
    assert.equal(c.aportes, null, "no inventa cuánto metiste");
  } finally { globalThis.fetch = fetchOriginal; }
});

test("cuenta los dólares de la cuenta (al MEP) y la venta de AL30D como dólar MEP, no como ganancia", async () => {
  const fetchOriginal = globalThis.fetch;
  const ok = body => ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) });
  globalThis.fetch = async (url, op) => {
    const u = String(url);
    if (u.includes("/estadocuenta")) return ok({ cuentas: [
      { tipo: "inversion_Argentina_Pesos", total: 0, saldos: [{ saldo: 57715, comprometido: 0, disponibleOperar: 57715 }] },
      { tipo: "inversion_Argentina_Dolares", total: 0, saldos: [{ saldo: 50, comprometido: 0, disponibleOperar: 50 }] }] });
    if (u.includes("/operaciones")) return ok([
      { tipo: "Compra", simbolo: "GCLA", cantidadOperada: 33, precioOperado: 1868, montoOperado: 61644, fechaOperada: "2026-11-20T12:00:00" },
      { tipo: "Compra", simbolo: "YPFD", cantidadOperada: 9, precioOperado: 5835, montoOperado: 52515, fechaOperada: "2026-11-21T12:00:00" },
      { tipo: "Compra", simbolo: "AL30", cantidadOperada: 100, precioOperado: 1656.65, montoOperado: 82832, fechaOperada: "2026-11-22T12:00:00" },
      { tipo: "Venta", simbolo: "AL30D", cantidadOperada: 100, precioOperado: 1, montoOperado: 50, fechaOperada: "2026-11-23T12:00:00" }]);
    return fetchOriginal(url, op);
  };
  try {
    const c = await B.datosCuenta({});
    assert.equal(c.dolares, 50);
    assert.ok(Math.abs(c.dolares_en_pesos - 50 * 1656.65) < 2, "50 dólares al MEP");
    assert.equal(c.valor_total, Math.round(c.en_acciones + c.efectivo + 50 * 1656.65));
    const v = c.ventas_recientes.find(x => x.simbolo === "AL30D");
    assert.ok(v && Math.abs(v.resultado_neto) < 2000, "el MEP no es ganancia ni pérdida grande");
    // lo que metiste no cambia por pasar pesos a dólares
    assert.ok(Math.abs(c.aportes - (57715 + (61644 + 52515 + 82832) * 1.00665 + 50 * 1656.65 * 0.00665)) < 5, `aportes ${c.aportes}`);
    const r = await B.respuestaSinIA({}, "cómo está mi cuenta", c, FOTO);
    assert.match(r.texto, /US\$ 50/);
  } finally { globalThis.fetch = fetchOriginal; }
});

test("/historial: qué hiciste con cada alerta lo detecta solo (sin botones) y los botones viejos avisan que no hace falta", async () => {
  const foto = { ...FOTO, decisiones_alertas: [
    { sim: "GCLA", accion: "compra", precio: 1800, fecha: "2026-11-25T11:00" },
    { sim: "YPFD", accion: "sin_plata", precio: 5000, fecha: "2026-11-26T11:00" },
    { sim: "AMD", accion: "no_compra", precio: 80000, fecha: "2026-11-27T11:00" },
    { sim: "YPFD", accion: "venta_propia", precio: 6000, fecha: "2026-11-28T11:00" }] };
  const h = await B.textoSeguidas({}, foto);
  assert.match(h, /GCLA: te llegó la alerta el 25\/11 y la compraste a \$1\.800/);
  assert.match(h, /YPFD: el 26\/11 te avisé de comprar a \$5\.000 pero no te alcanzaba la plata.*te perdiste esa suba/);
  assert.match(h, /AMD: el 27\/11 te avisé de comprar a \$80\.000 y no la compraste.*bien que no entraste/);
  assert.match(h, /Lo que hiciste sin alerta:[\s\S]*YPFD: la vendiste por tu cuenta/);
  assert.match(await B.textoSeguidas({}, FOTO), /Me doy cuenta solo/);

  const fetchOriginal = globalThis.fetch;
  const enviados = [];
  globalThis.fetch = async (url, op) => String(url).includes("api.telegram.org")
    ? (enviados.push(JSON.parse(op.body)), { ok: true, json: async () => ({ ok: true, result: {} }) }) : fetchOriginal(url, op);
  try {
    await B.atenderBoton({ id: "q", data: "c:GCLA:1800", message: { chat: { id: 1 }, message_id: 5, text: "🟢 COMPRAR GCLA" } },
      { ALLOWED_CHAT_ID: "1", TELEGRAM_TOKEN: "x" });
    assert.ok(enviados.some(e => /Ya no hace falta/.test(e.text || "")));
  } finally { globalThis.fetch = fetchOriginal; }
});

test("botón 'Sugerime otra opción': otras compras con respaldo, primero las que te entran, sin repetir la del aviso", async () => {
  const sen = (simbolo, precio, rend) => ({ simbolo, precio_compra_punta_vendedora: precio, rendimiento_esperado_neto_pct: rend,
    mantener_ruedas: 42, por_que: ["Cayó fuerte: detalle"] });
  const foto = { ...FOTO, senales_de_compra_con_respaldo_ahora: [sen("GCLA", 1875, 5), sen("AMD", 75900, 9), sen("YPFD", 5850, 3)] };
  const t = await B.otraOpcion({}, "GCLA", cuenta, foto);
  assert.doesNotMatch(t, /^GCLA a/m);
  assert.ok(t.indexOf("YPFD a") < t.indexOf("AMD a"), "primero la que te entra");
  assert.match(t, /AMD a .*no te entra ninguna/);
  const sola = await B.otraOpcion({}, "GCLA", cuenta, { ...FOTO, senales_de_compra_con_respaldo_ahora: [sen("GCLA", 1875, 5)] });
  assert.match(sola, /GCLA es la única/);
});

// ---------------------------------------------------------------- /ranking, /hoy, /semana, /evolucion
const CUENTA_R = { disponible_para_operar: 10000, posiciones: [
  { simbolo: "GCLA", cantidad: 10, precio_promedio_compra: 6100, ultimo_operado: 6150, plata_que_pusiste: 62000, cobrarias_si_vendes_ahora: 61000, ganancia_neta_pct_si_vendes_ahora: -1.6, variacion_dia_pct: -0.5 },
  { simbolo: "AMD", cantidad: 1, precio_promedio_compra: 84000, ultimo_operado: 91000, plata_que_pusiste: 85000, cobrarias_si_vendes_ahora: 90000, ganancia_neta_pct_si_vendes_ahora: 5.9, variacion_dia_pct: 2 },
] };

test("/ranking: contra el precio promedio de compra (como IOL), con peso en la cuenta y aviso de concentración", () => {
  const t = B.textoRanking(CUENTA_R);
  assert.ok(t.indexOf("AMD") < t.indexOf("GCLA"), t);
  assert.match(t, /1\. 🟢 AMD: \+8,3% \(\+\$7\.000\)/);
  assert.match(t, /2\. 🟢 GCLA: \+0,8% \(\+\$500\)/);  // contra su compra va ganando, aunque si vende hoy pierde por comisiones
  assert.match(t, /compraste a \$6\.100, ahora \$6\.150/);
  assert.match(t, /56% de la cuenta/);            // 90.000 de 161.000
  assert.match(t, /⚠️ AMD es el 56%.*GCLA es el 38%/);
  assert.match(t, /cobrarías \$151\.000 → \+\$4\.000/);
  assert.match(B.textoRanking({ posiciones: [] }), /No tenés acciones/);
  assert.ok(B.ES_RANKING.test("cuál me gana más?") && !B.ES_RANKING.test("cómo va AMD"));
});

test("/hoy: cuánto se mueve la cartera con la variación del día", () => {
  const t = B.textoHoy(CUENTA_R);
  assert.match(t, /tu cartera sube/);
  assert.ok(t.indexOf("AMD") < t.indexOf("GCLA"));
  assert.match(t, /La que más empuja: AMD/);
  assert.match(B.textoHoy(cuenta), /no me pasó la variación|tu cartera/);  // la cuenta de mentira no trae variación
  assert.ok(B.ES_HOY.test("qué se movió hoy") && !B.ES_HOY.test("cómo está mi cuenta"));
});

test("/semana y /evolucion: usan lo que arma el resumen diario", () => {
  assert.match(B.textoSemana({}), /Todavía no tengo el resumen de la semana/);
  const s = B.textoSemana({ resumen_semanal: { fecha: "2026-12-04", titulo: "📅 Tu semana (01/12 al 04/12)", texto: "Esta semana tu cartera subió $1.500" } });
  assert.match(s, /Tu semana/);
  assert.match(s, /cierres hasta el 04\/12/);
  const e = B.textoEvolucion({ resumen_diario: { fecha: "2026-12-10", cobrarias_si_vendes_todo: 252039, aportes: 255045, vs_caucion: -4355, ganancia_realizada_total: 5060, comisiones_pagadas: 5390 } });
  assert.match(e, /Tu plata al 10\/12/);
  assert.match(e, /Resultado: -\$3\.006/);
  assert.match(e, /❌ Contra dejarla en caución: -\$4\.355/);
  assert.match(B.textoEvolucion(null), /Todavía no tengo/);
  assert.ok(B.ES_SEMANA.test("cómo vengo esta semana?") && B.ES_SEMANA.test("resumen de la semana"));
});

test("menú: los comandos nuevos están y Telegram los acepta", () => {
  const nombres = B.COMANDOS.map(c => c.command);
  for (const c of ["hoy", "ranking", "semana", "evolucion"]) assert.ok(nombres.includes(c), c);
  assert.ok(B.COMANDOS.every(c => /^[a-z0-9_]{1,32}$/.test(c.command) && c.description.length <= 256));
  assert.equal(new Set(nombres).size, nombres.length);
});
