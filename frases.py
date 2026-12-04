"""Frase del día: pensamientos de filósofos clásicos (dominio público), en castellano.
Rota según el día del año, así cada día toca una distinta."""
from __future__ import annotations

from datetime import date

FRASES = [
    ("Toda la desgracia de los hombres viene de una sola cosa: no saber quedarse tranquilos en una habitación.", "Blaise Pascal"),
    ("No son las cosas las que nos perturban, sino las opiniones que tenemos sobre ellas.", "Epicteto"),
    ("Sufrimos más en la imaginación que en la realidad.", "Séneca"),
    ("Si uno no sabe hacia qué puerto navega, ningún viento le es favorable.", "Séneca"),
    ("No es que tengamos poco tiempo, sino que perdemos mucho.", "Séneca"),
    ("La riqueza es esclava del sabio y ama del necio.", "Séneca"),
    ("Mientras esperamos vivir, la vida pasa.", "Séneca"),
    ("Tenés poder sobre tu mente, no sobre los acontecimientos. Date cuenta de esto y encontrarás fuerza.", "Marco Aurelio"),
    ("La felicidad de tu vida depende de la calidad de tus pensamientos.", "Marco Aurelio"),
    ("Si no es correcto, no lo hagas; si no es verdad, no lo digas.", "Marco Aurelio"),
    ("Ninguna cosa grande se hace de repente.", "Epicteto"),
    ("Primero decí qué querés ser; después hacé lo que tengas que hacer.", "Epicteto"),
    ("Es imposible que alguien aprenda lo que cree que ya sabe.", "Epicteto"),
    ("No importa lo lento que vayas, siempre y cuando no te detengas.", "Confucio"),
    ("Saber que sabés lo que sabés y que no sabés lo que no sabés: ese es el verdadero conocimiento.", "Confucio"),
    ("Un viaje de mil millas comienza con un solo paso.", "Lao Tsé"),
    ("La naturaleza no se apura, y sin embargo todo se cumple.", "Lao Tsé"),
    ("Conocer a los demás es inteligencia; conocerse a uno mismo es sabiduría.", "Lao Tsé"),
    ("Nadie se baña dos veces en el mismo río.", "Heráclito"),
    ("El carácter de una persona es su destino.", "Heráclito"),
    ("Solo sé que no sé nada.", "Sócrates"),
    ("Mi vida estuvo llena de desgracias, la mayoría de las cuales nunca sucedieron.", "Michel de Montaigne"),
    ("Todo lo excelente es tan difícil como raro.", "Baruch Spinoza"),
    ("Rara vez pensamos en lo que tenemos, pero siempre en lo que nos falta.", "Arthur Schopenhauer"),
    ("No arruines lo que tenés deseando lo que no tenés.", "Epicuro"),
    ("Es mala la decisión que no puede cambiarse.", "Publilio Siro"),
    ("Atrevete a saber.", "Immanuel Kant"),
    ("Quien tiene un porqué para vivir puede soportar casi cualquier cómo.", "Friedrich Nietzsche"),
    ("La vida solo puede entenderse mirando hacia atrás, pero debe vivirse mirando hacia adelante.", "Søren Kierkegaard"),
    ("Lo mejor es enemigo de lo bueno.", "Voltaire"),
    ("Una inversión en conocimiento paga el mejor interés.", "Benjamin Franklin"),
]


def del_dia(d: date | None = None) -> tuple[str, str]:
    d = d or date.today()
    return FRASES[d.toordinal() % len(FRASES)]
