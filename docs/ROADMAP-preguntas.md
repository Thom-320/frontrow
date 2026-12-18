# Preguntas en clase — hoja de ruta

Pedido de Thomas (8-dic-2026): que FrontRow escuche la clase y, cuando el profesor quiera, le recomiende preguntas
según lo que explicó, o cree preguntas nuevas a partir de esa explicación. Al menor costo posible.

## Decisiones

- **Generar con Muse por OpenCode Go**, no con Groq `llama-3.3-70b` (Thomas: «ese modelo es malísimo»).
  La generación no reutiliza el modelo del resumen.
- **Nada automático:** el modelo solo se llama cuando el profesor aprieta «Create with AI». Nunca con temporizador.
- **Primero el banco ($0):** búsqueda FTS5 con las palabras clave de los últimos minutos; sin llamar a ningún modelo.
- **Al modelo solo llega texto**, nunca audio. Si el aula tiene estudiantes, mejor transcribir en local (`faster-whisper`).
- **El profesor aprueba:** edita, marca la correcta o descarta antes de proyectar. Nada llega solo a los estudiantes.

## v1 (rama `feat/preguntas-sugeridas`)

- `frontrow/questions.py`: banco FTS5 + generación con Muse (`x-opencode-session` con hash, `max_tokens` 4000).
- `POST /api/sessions/<id>/questions` `{minutes, count, generate}`, tool MCP `frontrow_questions`
  (también por el puente stdio) y `frontrow questions [--generate]`.
- PWA: botón **Questions**, panel del profesor (editar, marcar la correcta, descartar) y modo **Project**
  a pantalla completa (Mostrar respuesta con espacio, ←/→, Esc).

## v2 (pendiente)

- QR en el modo Proyectar para que los estudiantes respondan desde el celular, sin cuenta.
- El profesor ve en vivo el porcentaje que acertó cada opción.
- Versión Cloudflare (`worker/`): portar el endpoint y el panel.
