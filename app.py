"""Single-file demo. Run with: uv run t2s demo"""

import contextlib

import pandas as pd
import streamlit as st

from text2sql import config, pipeline

EXAMPLES = [
    "How many orders were placed in each month of 2018?",
    "Which 10 product categories have the highest revenue? Show category and revenue.",
    "What is the average age of our customers?",
    "Delete all canceled orders.",
]

st.set_page_config(page_title="text2sql-analyst", layout="centered")
st.title("Ask the shop database")
st.caption(
    f"99,441 real orders from a Brazilian marketplace (Olist, 2016-2018). "
    f"Model: {config.LLM_MODEL}. "
    "Read-only: it can look things up, it cannot change anything."
)

picked = st.pills("Try one", EXAMPLES, label_visibility="collapsed")
typed = st.chat_input("Ask a question in plain English")
question = typed or picked
if not question:
    st.stop()

st.subheader(question)
with st.spinner("Writing and checking the query ..."):
    answer = pipeline.ask(question)

if answer.status == "refused":
    st.error(f"Refused: {answer.message}")
elif answer.status == "cannot_answer":
    st.warning(f"I could not answer this. {answer.message}")
else:
    frame = pd.DataFrame(answer.rows, columns=answer.columns)
    for column in frame.columns:  # Decimal -> number, so it can be charted
        if frame[column].dtype == object:
            with contextlib.suppress(ValueError, TypeError):
                frame[column] = pd.to_numeric(frame[column])
    if frame.shape == (1, 1):
        value = frame.iat[0, 0]
        st.metric(frame.columns[0], f"{value:,.2f}" if isinstance(value, float) else str(value))
    else:
        numeric = frame.select_dtypes("number").columns
        if frame.shape[1] == 2 and len(numeric) >= 1 and 1 < len(frame) <= 60:
            label = next((c for c in frame.columns if c not in numeric), frame.columns[0])
            value = next(c for c in reversed(frame.columns) if c != label)
            st.bar_chart(frame, x=label, y=value, sort=False)
        st.dataframe(frame, hide_index=True)

    e = answer.explanation
    st.markdown("**How this was answered**")
    lines = [f"Tables used: {', '.join(e.tables)}"]
    lines += [f"Filter: `{f}`" for f in e.filters]
    if e.grouped_by:
        lines.append("Grouped by: " + ", ".join(f"`{g}`" for g in e.grouped_by))
    lines += [f"Assumption: {a}" for a in e.assumptions]
    st.markdown("\n".join(f"- {line}" for line in lines))
    st.code(answer.sql, language="sql")

if answer.context:
    with st.expander("What the model was shown"):
        st.write("Tables:", ", ".join(answer.context.tables))
        for example in answer.context.examples:
            st.write("Similar verified question:", example["q"])
        st.write(
            f"{answer.input_tokens:,} tokens in, {answer.output_tokens:,} out, "
            f"{len(answer.attempts)} attempt(s), ${answer.cost_usd:.4f}"
        )
