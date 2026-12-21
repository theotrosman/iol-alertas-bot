// Pruebas del bot: corren solas en GitHub antes de publicarlo (si alguna falla, NO se publica y sigue la versión anterior).
// Correr a mano:  node --test bot/test
// No tocan IOL, Telegram ni Groq: todo lo de afuera se simula con un "fetch" de mentira.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// el bot no exporta sus funciones internas (Cloudflare no lo permite): se cargan desde una copia
const FUNCIONES = ["plataEn", "preguntarIA", "ES_OPINION", "datosParaOpinar", "respuestaSinIA", "lectura", "textoHistorial", "textoArgentinas", "ES_ORDEN", "ES_SALUDO",
  "QUIERE_INVERTIR", "textoSeguidas", "datosCuenta", "crearAviso", "revisarAvisos", "textoAvisos", "causaGroq", "limpiar", "$", "pc", "atenderBoton", "otraOpcion",
  "textoRanking", "textoHoy", "textoSemana", "textoEvolucion", "ES_SEMANA", "ES_RANKING", "ES_HOY", "COMANDOS",
  "atenderPiloto", "textoPiloto", "fechaProgramada", "noMolestar", "atender", "gananciaEntre", "resumenPendientes", "atenderWallet", "ES_PAUSA", "ES_SEGUIR", "ES_NO_OPERAR", "entenderPedido"];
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


test("piloto: pausa, no compres, pedido con confirmación y pasar a real solo con la API validada", async () => {
  const kv = new Map();
  const env = { ALLOWED_CHAT_ID: "1", MEMORIA: { get: async (k, t) => kv.has(k) ? (t === "json" ? JSON.parse(kv.get(k)) : kv.get(k)) : null,
    put: async (k, v) => kv.set(k, v), delete: async k => kv.delete(k),
    list: async ({ prefix }) => ({ keys: [...kv.keys()].filter(k => k.startsWith(prefix)).map(name => ({ name })), list_complete: true }) } };
  const enviados = [];
  const fetchOriginal = globalThis.fetch;
  globalThis.fetch = async (url, op) => {
    if (String(url).includes("api.telegram.org")) { enviados.push(JSON.parse(op.body)); return { json: async () => ({ ok: true, result: {} }) }; }
    if (String(url).includes("api.github.com")) return { ok: true, json: async () => ({ ...FOTO, piloto: { simulado: { efectivo: 100000, valor: 400000, posiciones: {} } } }) };
    return fetchOriginal(url, op);
  };
  const ultimo = () => enviados[enviados.length - 1].text || "";
  const control = () => JSON.parse(kv.get("piloto:control"));
  try {
    assert.ok(B.ES_PAUSA.test("pausá el piloto") && B.ES_PAUSA.test("/pausar") && !B.ES_PAUSA.test("para qué sirve AMD"));
    await B.atenderPiloto(env, "1", "/pausar");
    assert.equal(control().pausado, true);
    await B.atenderPiloto(env, "1", "/seguir");
    assert.equal(control().pausado, false);
    await B.atenderPiloto(env, "1", "no compres amd");
    assert.deepEqual(control().no_comprar, ["AMD"]);
    assert.match(ultimo(), /no va a comprar AMD/);
    await B.atenderPiloto(env, "1", "ya podés comprar AMD");
    assert.deepEqual(control().no_comprar, []);
    // pedido: primero pide confirmación, recién con el botón queda anotado
    env.GITHUB_TOKEN = "g"; env.GITHUB_REPO = "x/y";  // la foto: simulación con $100.000 de efectivo
    await B.atenderPiloto(env, "1", "/compra GCLA 50000");
    assert.match(ultimo(), /Comprar 26 GCLA a ~\$1\.875.*en la simulación[\s\S]*¿Confirmás\?/);
    assert.ok(!kv.has("piloto:pedidos"));
    const id = enviados[enviados.length - 1].reply_markup.inline_keyboard[0][0].callback_data;
    await B.atenderBoton({ id: "q", data: id, message: { chat: { id: 1 }, message_id: 7, text: "x" } }, env);
    assert.equal(JSON.parse(kv.get("piloto:pedidos"))[0].simbolo, "GCLA");
    assert.equal(JSON.parse(kv.get("piloto:pedidos"))[0].monto, 50000);
    await B.atenderPiloto(env, "1", "/compra MUU 50000");
    assert.match(ultimo(), /No encontré MUU en IOL/, "un ticker que no existe no se anota");
    delete env.GITHUB_TOKEN;
    // a real: sin la API de órdenes validada no deja
    await B.atenderPiloto(env, "1", "/piloto real");
    assert.match(ultimo(), /Todavía no puedo pasar a real/);
    assert.notEqual(control().modo, "real");
    assert.match(B.textoPiloto({ modo: "simulado", pausado: false, no_comprar: [], no_vender: ["VALE"] },
      { piloto: { simulado: { desde: "2026-12-11", capital_inicial: 200000, valor: 203000, efectivo: 1000, resultado_pct: 1.5, posiciones: {} },
        entrenamiento: { desde: "2025-01-17", hasta: "2026-11-27", capital: 1000000, final: 1733801, resultado_pct: 73.4, operaciones: 123,
          promedio_pct: 7.5, peor_caida_pct: -20.3, abiertas_perdiendo: ["T", "NKE"] } } }),
      /SIMULADO[\s\S]*\+1,5%[\s\S]*Entrenado con el pasado \(2025-01 a 2026-11[\s\S]*\+73,4%[\s\S]*No vende: VALE/);
  } finally { globalThis.fetch = fetchOriginal; }
});


test("piloto: programar el arranque real para el lunes, confirmado con botón", async () => {
  // viernes 11/12/2026 a las 20 hs de Argentina
  const vie = new Date("2026-12-11T23:00:00Z");
  assert.equal(B.fechaProgramada("lunes", vie), "2026-12-14");
  assert.equal(B.fechaProgramada("14/12", vie), "2026-12-14");
  assert.equal(B.fechaProgramada("mañana", vie), "2026-12-12");
  assert.equal(B.fechaProgramada("domingo", vie), null);
  const kv = new Map();
  const env = { ALLOWED_CHAT_ID: "1", MEMORIA: { get: async (k, t) => kv.has(k) ? (t === "json" ? JSON.parse(kv.get(k)) : kv.get(k)) : null,
    put: async (k, v) => kv.set(k, v), delete: async k => kv.delete(k) } };
  const enviados = [];
  const fetchOriginal = globalThis.fetch;
  globalThis.fetch = async (url, op) => {
    if (String(url).includes("api.telegram.org")) { enviados.push(JSON.parse(op.body)); return { json: async () => ({ ok: true, result: {} }) }; }
    return fetchOriginal(url, op);
  };
  try {
    await B.atenderPiloto(env, "1", "/piloto real lunes");
    const m = enviados[enviados.length - 1];
    assert.match(m.text, /podés perder plata/);
    assert.ok(!kv.has("piloto:control"), "sin tocar el botón no se programa nada");
    await B.atenderBoton({ id: "q", data: m.reply_markup.inline_keyboard[0][0].callback_data, message: { chat: { id: 1 }, message_id: 3, text: "x" } }, env);
    const c = JSON.parse(kv.get("piloto:control"));
    assert.match(c.real_desde, /^\d{4}-\d{2}-\d{2}$/);
    assert.equal(c.modo, "simulado", "hasta ese día sigue en simulado");
    await B.atenderPiloto(env, "1", "/piloto simulado");
    assert.equal(JSON.parse(kv.get("piloto:control")).real_desde, null, "/piloto simulado cancela lo programado");
  } finally { globalThis.fetch = fetchOriginal; }
});


test("/nomolestar on y off: frena lo que el bot manda solo, pero contesta si le escribís", async () => {
  const kv = new Map();
  const env = { ALLOWED_CHAT_ID: "1", MEMORIA: { get: async (k, t) => kv.has(k) ? (t === "json" ? JSON.parse(kv.get(k)) : kv.get(k)) : null,
    put: async (k, v) => kv.set(k, v), delete: async k => kv.delete(k),
    list: async ({ prefix }) => ({ keys: [...kv.keys()].filter(k => k.startsWith(prefix)).map(name => ({ name })), list_complete: true }) } };
  const enviados = [];
  const fetchOriginal = globalThis.fetch;
  globalThis.fetch = async (url, op) => {
    if (String(url).includes("api.telegram.org")) { enviados.push(JSON.parse(op.body)); return { json: async () => ({ ok: true, result: {} }) }; }
    return fetchOriginal(url, op);
  };
  try {
    const mod = await import(join(dir, "bot.mjs"));
    const atender = (t, id) => B.atender({ update_id: id, message: { chat: { id: 1 }, text: t } }, env);
    await atender("/nomolestar on", 901);
    assert.equal(await B.noMolestar(env), true);
    assert.match(enviados[enviados.length - 1].text, /No molestar activado[\s\S]*ni por mail[\s\S]*\/nomolestar off/);
    // GitHub guarda lo que no te manda
    const guardar = t => mod.default.fetch(new Request("https://bot/nomolestar/guardar", { method: "POST",
      headers: { "X-Clave": "s", "Content-Type": "application/json" }, body: JSON.stringify({ texto: t }) }), { ...env, WEBHOOK_SECRET: "s" }, {});
    await guardar("🤖 Piloto: mandé la orden — compré 3 AMD a $10.000\nmás detalle");
    await guardar("🟢 [COMPRA] Comprar MU a $3.000\ndetalle");
    await atender("/nomolestar off", 902);
    assert.equal(await B.noMolestar(env), false);
    const res = enviados[enviados.length - 1].text;
    assert.match(res, /Volví[\s\S]*El piloto compró 3 AMD[\s\S]*Señales del sistema: compra en MU/);
    assert.doesNotMatch(res, /más detalle/);
    assert.equal(enviados.filter(e => /Volví/.test(e.text || "")).length, 1, "un solo mensaje");
    assert.ok(res.split("\n").length <= 8, "corto");
    assert.ok(!kv.has("nomolestar:pendientes"), "al volver se vacía");
    await atender("/nomolestar", 903);
    assert.equal(await B.noMolestar(env), true, "/nomolestar solo también lo activa");
    // con no molestar, los avisos de precio no se revisan (quedan guardados para después)
    await B.crearAviso(env, "AMD", "70000");
    const n = enviados.length;
    await B.revisarAvisos(env);
    assert.equal(enviados.length, n);
    assert.match(await B.textoAvisos(env), /AMD/);
    // la clave para GitHub: lo puede leer y cambiar con DIARIO_CLAVE
    const r = await mod.default.fetch(new Request("https://bot/nomolestar", { headers: { "X-Clave": "s" } }), { ...env, WEBHOOK_SECRET: "s" }, {});
    assert.equal((await r.json()).activo, true);
  } finally { globalThis.fetch = fetchOriginal; }
});


test("no molestar: el resumen dice cuánto ganaste en pesos y dólares, sin contar depósitos", () => {
  const a = { valor: 1000000, aportes: 900000, mep: 1000 }, b = { valor: 1250000, aportes: 1100000, mep: 1100 };
  const g = B.gananciaEntre(a, b);
  assert.equal(g.pesos, 50000, "subió 250 mil pero 200 mil fueron depósito");
  assert.equal(Math.round(g.usd), Math.round(1250000 / 1100 - 1000 - 200000 / 1100));
  const t = B.resumenPendientes([{ fecha: "2026-12-14T15:00:00Z", texto: "🤖 Piloto: mandé la orden — compré 3 AMD a $10.000" }],
    "2026-12-11T23:58:00Z", g);
  assert.match(t, /💰 Ganaste \+\$50\.000 \(\+5,0%\) · en dólares [+-]US\$[\d.]+ \(sin contar los \$200\.000 que depositaste\)/);
  assert.match(B.resumenPendientes([], null, B.gananciaEntre(a, { ...a, valor: 950000 })), /📉 Perdiste -\$50\.000/);
  assert.doesNotMatch(B.resumenPendientes([], null, null), /Ganaste|Perdiste/, "sin foto inicial no inventa números");
});


test("billetera: firma obligatoria, contraseña y PIN dan la llave, y 3 fallos por hora bloquean", async () => {
  const { webcrypto: C } = await import("node:crypto");
  const kp = await C.subtle.generateKey({ name: "RSA-PSS", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
  const b64 = u => Buffer.from(u).toString("base64");
  const kv = new Map();
  const env = { WALLET_PUBLICA: b64(await C.subtle.exportKey("spki", kp.publicKey)),
    MEMORIA: { get: async (k, t) => kv.has(k) ? (t === "json" ? JSON.parse(kv.get(k)) : kv.get(k)) : null,
               put: async (k, v) => kv.set(k, v), delete: async k => kv.delete(k) } };
  const h = async (sal, txt) => Buffer.from(await C.subtle.digest("SHA-256", Buffer.concat([sal, Buffer.from(txt)]))).toString("hex");
  const s1 = Buffer.from("sal-uno-16bytes!"), s2 = Buffer.from("sal-dos-16bytes!");
  const datos = JSON.stringify({ k: "LLAVE", clave_sal: b64(s1), clave_hash: await h(s1, "USUARIO\nclave buena"),
    pin_sal: b64(s2), pin_hash: await h(s2, "123456"), fecha: new Date().toISOString() });
  const firma = b64(await C.subtle.sign({ name: "RSA-PSS", saltLength: 32 }, kp.privateKey, Buffer.from(datos)));
  const pedir = (ruta, body) => B.atenderWallet(new Request("https://x" + ruta, { method: "POST", body: JSON.stringify(body) }), env, new URL("https://x" + ruta));
  assert.equal((await pedir("/wallet/registrar", { datos, firma: b64(Buffer.from("trucha")) })).status, 403, "sin la firma no registra");
  assert.equal((await pedir("/wallet/registrar", { datos, firma })).status, 200);
  assert.equal((await (await pedir("/wallet/entrar", { usuario: "USUARIO", clave: "clave buena" })).json()).k, "LLAVE");
  assert.equal((await (await pedir("/wallet/entrar", { pin: "123456" })).json()).k, "LLAVE");
  for (const quedan of [2, 1, 0]) assert.equal((await (await pedir("/wallet/entrar", { pin: "000000" })).json()).quedan, quedan);
  const r = await pedir("/wallet/entrar", { pin: "123456" });
  assert.equal(r.status, 429, "bloqueado aunque ahora ponga el PIN bueno");
  assert.ok((await r.json()).espera_min > 0);
  const j = await (await pedir("/wallet/entrar", { usuario: "USUARIO", clave: "clave buena" })).json();
  assert.equal(j.k, "LLAVE", "la contraseña tiene su propio límite");
  // manejar el piloto desde la página: solo con una sesión válida, y "real" pide confirmación y la API de IOL probada
  assert.equal(j.piloto.modo, "simulado");
  assert.equal((await pedir("/wallet/piloto", { sesion: "f".repeat(48), accion: "apagado" })).status, 401, "sin sesión no toca nada");
  assert.equal((await (await pedir("/wallet/piloto", { sesion: j.sesion, accion: "pausar" })).json()).piloto.pausado, true);
  assert.equal((await (await pedir("/wallet/piloto", { sesion: j.sesion, accion: "seguir" })).json()).piloto.pausado, false);
  assert.equal((await pedir("/wallet/piloto", { sesion: j.sesion, accion: "real" })).status, 400, "real sin confirmar no pasa");
  assert.equal((await pedir("/wallet/piloto", { sesion: j.sesion, accion: "real", confirmo: true })).status, 409, "real sin la API probada no pasa");
  assert.equal((await (await pedir("/wallet/piloto", { sesion: j.sesion, accion: "apagado" })).json()).piloto.modo, "apagado");
  assert.equal(JSON.parse(kv.get("piloto:control")).modo, "apagado", "se guarda donde lo lee el piloto real");
});

test("modo opinión: detecta el pedido, le pasa a la IA todos los datos y deja una respuesta larga", async () => {
  for (const q of ["qué opinás de VALE?", "dame tu opinión del piloto", "por qué viene perdiendo el piloto?",
                   "conviene comprar NVDA?", "analizame la cartera", "qué harías con la plata?"]) assert.match(q, B.ES_OPINION, q);
  for (const q of ["cómo vengo", "cuánta plata tengo", "noticias de VALE"]) assert.doesNotMatch(q, B.ES_OPINION, q);

  const foto = { ...FOTO, cuenta_ahora: { aportes: 273887, valor_total: 261361, profit: -12525, realizado: 5060, comisiones: 5477 },
    medicion: ["Alertas de compra: 27 (0 cerradas, 27 abiertas). Ganadoras: 0 de 27.", "Detalle:", "   15/12 PBR abierta -1,7%"],
    piloto: { modo: "real", compras_frenadas: 80.9, hoy: [], validacion: { intocable_desde: "2026-04-28",
      intocable: { sistema: { n: 580, media_pct: -0.23, ganadoras_pct: 51.4 }, todas: { n: 1964, media_pct: -0.99 } } } } };
  const d = B.datosParaOpinar(foto);
  assert.equal(d.tu_cuenta_desde_que_empezaste.resultado_total, "-$12.525");
  assert.equal(d.prueba_ciega_de_las_senales.senales_del_sistema.n, 580);
  assert.deepEqual(d.alertas_reales_hasta_hoy, ["Alertas de compra: 27 (0 cerradas, 27 abiertas). Ganadoras: 0 de 27."]);

  const fetchOriginal = globalThis.fetch;
  let enviado;
  globalThis.fetch = async (url, op) => {
    if (String(url).includes("api.groq.com")) {
      enviado = JSON.parse(op.body);
      const parrafos = ["Uno.", "Dos.", "Tres.", "Cuatro.", "Cinco.", "Mi lectura: esperá."];
      return { ok: true, status: 200, json: async () => ({ choices: [{ message: { content: JSON.stringify({ parrafos, imagen: "ninguna" }) } }] }) };
    }
    return fetchOriginal(url, op);
  };
  try {
    const r = await B.preguntarIA({ GROQ_API_KEY: "x" }, cuenta, foto, [], "qué opinás del piloto?", { opinion: true });
    assert.equal(r.texto.split("\n\n").length, 6, "en modo opinión no se corta a 3 párrafos");
    const sys = enviado.messages.filter(m => m.role === "system").map(m => m.content).join("\n");
    assert.match(sys, /MODO OPINIÓN/);
    assert.match(sys, /prueba_ciega_de_las_senales/);
    assert.ok(enviado.max_tokens > 900);
    const corta = await B.preguntarIA({ GROQ_API_KEY: "x" }, cuenta, foto, [], "cuánto tengo en VALE?");
    assert.equal(corta.texto.split("\n\n").length, 3, "lo normal sigue corto");
  } finally { globalThis.fetch = fetchOriginal; }
});


test("piloto por el chat: entiende órdenes y preferencias en criollo, y las preguntas no son órdenes", () => {
  const E = B.entenderPedido;
  assert.deepEqual(E("/piloto compra xrox"), { tipo: "orden", lado: "compra", simbolo: "XROX", monto: null, cantidad: null, proporcion: null });
  assert.equal(E("comprá XROX").simbolo, "XROX");
  assert.equal(E("comprá AMD 50 lucas").monto, 50000);
  assert.equal(E("/compra AMD 50000").monto, 50000);
  assert.equal(E("comprá 10 GGAL").cantidad, 10);
  assert.equal(E("poné más plata en GCLA").simbolo, "GCLA");
  assert.equal(E("poné más plata en GCLA").lado, "compra");
  const v = E("vendé la mitad de YPFD");
  assert.equal(v.lado, "venta"); assert.equal(v.simbolo, "YPFD"); assert.equal(v.proporcion, 0.5);
  assert.equal(E("vendé 5 VALE").cantidad, 5);
  assert.equal(E("/vende VALE 5").cantidad, 5);
  assert.equal(E("vendé 30% de AMD").proporcion, 0.3);
  assert.equal(E("vendé todas las GCLA").proporcion, null, "todas = sin cantidad");
  assert.deepEqual(E("no compres más CEDEARs"), { tipo: "grupo", grupo: "cedears", accion: "evitar" });
  assert.deepEqual(E("comprá también acciones argentinas"), { tipo: "grupo", grupo: "acciones", accion: "incluir" });
  assert.deepEqual(E("ya podés comprar cedears"), { tipo: "grupo", grupo: "cedears", accion: "permitir" });
  assert.deepEqual(E("pausate hasta el lunes"), { tipo: "pausa_hasta", dia: "lunes" });
  assert.deepEqual(E("no más de 10% en AMD"), { tipo: "tope", simbolo: "AMD", pct: 10 });
  assert.deepEqual(E("sacá el tope de AMD"), { tipo: "tope", simbolo: "AMD", pct: null });
  for (const q of ["compro XROX?", "¿vendo YPFD?", "conviene vender GCLA", "vende mis acciones", "qué opinás de comprar AMD", "no compres amd", "hola"])
    assert.equal(E(q), null, q);
});

test("piloto por el chat: /piloto compra xrox confirma con precio y, si pisa una regla, lo avisa; las preferencias quedan guardadas", async () => {
  const kv = new Map();
  const env = { ALLOWED_CHAT_ID: "1", GITHUB_TOKEN: "g", GITHUB_REPO: "x/y",
    MEMORIA: { get: async (k, t) => kv.has(k) ? (t === "json" ? JSON.parse(kv.get(k)) : kv.get(k)) : null,
      put: async (k, v) => kv.set(k, v), delete: async k => kv.delete(k) } };
  const enviados = [];
  const fetchOriginal = globalThis.fetch;
  PRECIOS.XROX = 906;
  const foto = { ...FOTO, piloto: { simulado: { efectivo: 50000, valor: 120000, posiciones: { XROX: { cantidad: 11, ppc: 1138 }, GCLA: { cantidad: 10, ppc: 1500 } } } } };
  globalThis.fetch = async (url, op) => {
    if (String(url).includes("api.telegram.org")) { enviados.push(JSON.parse(op.body)); return { json: async () => ({ ok: true, result: {} }) }; }
    if (String(url).includes("api.github.com")) return { ok: true, json: async () => foto };
    return fetchOriginal(url, op);
  };
  const ultimo = () => enviados[enviados.length - 1];
  const tocar = async (m, i = 0) => B.atenderBoton({ id: "q", data: m.reply_markup.inline_keyboard[0][i].callback_data,
    message: { chat: { id: 1 }, message_id: 9, text: "x" } }, env);
  try {
    // compra sin monto: elige lo que entra hasta el tope (15% de 120.000 menos lo que ya tiene), y dice que promedia
    await B.atender({ update_id: 7701, message: { chat: { id: 1 }, text: "/piloto compra xrox" } }, env);
    let m = ultimo();
    assert.match(m.text, /Entendí: comprar XROX/);
    assert.match(m.text, /Comprar \d+ XROX a ~\$906 c\/u.*en la simulación/);
    assert.match(m.text, /promediar a la baja/);
    assert.equal(m.reply_markup.inline_keyboard[0][0].text, "✅ Sí, hacelo");
    assert.ok(!kv.has("piloto:pedidos"), "sin tocar el botón no se anota");
    await tocar(m);
    const ped = JSON.parse(kv.get("piloto:pedidos"))[0];
    assert.equal(ped.simbolo, "XROX"); assert.equal(ped.modo, "simulado"); assert.equal(ped.precio_ref, 906);
    assert.ok(ped.monto > 5000 && ped.monto <= 120000 * 0.15, ped.monto);
    // la frase libre equivalente hace lo mismo
    await B.atender({ update_id: 7702, message: { chat: { id: 1 }, text: "comprá XROX" } }, env);
    assert.match(ultimo().text, /Entendí: comprar XROX/);
    // venta en pérdida: lo avisa, el botón dice "igual" y el pedido lleva que aceptaste vender perdiendo
    await B.atender({ update_id: 7703, message: { chat: { id: 1 }, text: "vendé la mitad de XROX" } }, env);
    m = ultimo();
    assert.match(m.text, /Vender 5 de tus 11 XROX/);
    assert.match(m.text, /PÉRDIDA/);
    assert.equal(m.reply_markup.inline_keyboard[0][0].text, "⚠️ Sí, igual hacelo");
    await tocar(m);
    const v = JSON.parse(kv.get("piloto:pedidos"))[1];
    assert.equal(v.proporcion, 0.5); assert.deepEqual(v.acepta, ["perdida"]);
    // cancelar no anota nada
    await B.atender({ update_id: 7704, message: { chat: { id: 1 }, text: "vendé GCLA" } }, env);
    await tocar(ultimo(), 1);
    assert.equal(JSON.parse(kv.get("piloto:pedidos")).length, 2);
    // no tenés: no hay nada que confirmar
    await B.atender({ update_id: 7705, message: { chat: { id: 1 }, text: "vendé AMD" } }, env);
    assert.match(ultimo().text, /No tenés AMD/); assert.ok(!ultimo().reply_markup);
    // preferencias: quedan en el control que lee el piloto
    await B.atender({ update_id: 7706, message: { chat: { id: 1 }, text: "no compres más CEDEARs" } }, env);
    await B.atender({ update_id: 7707, message: { chat: { id: 1 }, text: "no más de 10% en GCLA" } }, env);
    await B.atender({ update_id: 7708, message: { chat: { id: 1 }, text: "pausate hasta el lunes" } }, env);
    await B.atender({ update_id: 7709, message: { chat: { id: 1 }, text: "comprá también acciones argentinas" } }, env);
    assert.match(ultimo().text, /mejores reglas aunque no pasaron el backtest estricto/);
    const c = JSON.parse(kv.get("piloto:control"));
    assert.deepEqual(c.evitar_grupos, ["cedears"]); assert.deepEqual(c.incluir_grupos, ["acciones"]);
    assert.deepEqual(c.topes, { GCLA: 10 }); assert.match(c.pausado_hasta, /^\d{4}-\d{2}-\d{2}$/);
    // comprar un CEDEAR que le dijiste que no: lo avisa
    PRECIOS.KO = 2000;
    foto.estado_universo = { ...FOTO.estado_universo, KO: { grupo: "cedears" } };
    await B.atender({ update_id: 7710, message: { chat: { id: 1 }, text: "comprá KO 10 lucas" } }, env);
    assert.match(ultimo().text, /no compre CEDEARs/); assert.match(ultimo().text, /pausado/);
    await B.atender({ update_id: 7711, message: { chat: { id: 1 }, text: "/seguir" } }, env);
    assert.equal(JSON.parse(kv.get("piloto:control")).pausado_hasta, null);
  } finally { globalThis.fetch = fetchOriginal; delete PRECIOS.XROX; delete PRECIOS.KO; }
});
