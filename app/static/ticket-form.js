(() => {
  "use strict";

  const form = document.querySelector(".ticket-form-layout");
  const amountInput = document.getElementById("amount");
  const typeInput = document.getElementById("ticket_type");
  const totalEl = document.getElementById("summary-total");
  const nowEl = document.getElementById("summary-now");
  const balanceEl = document.getElementById("summary-balance");
  const noteEl = document.getElementById("summary-note");

  if (!form || !amountInput || !typeInput || !totalEl || !nowEl || !balanceEl || !noteEl) {
    return;
  }

  const currency = document.querySelector(".payment-summary").dataset.currency;
  const money = new Intl.NumberFormat(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  function formatAmount(cents) {
    return currency + " " + money.format(cents / 100);
  }

  function parseCents(value) {
    const normalized = value.replace(/[\s,]/g, "");
    const match = normalized.match(/^(\d+)(?:\.(\d+))?$/);
    if (!match) {
      return null;
    }

    const fraction = match[2] || "";
    if (fraction.length > 2 && /[^0]/.test(fraction.slice(2))) {
      return null;
    }

    const cents = Number(match[1]) * 100 + Number((fraction + "00").slice(0, 2));
    return Number.isSafeInteger(cents) && cents <= 1_000_000_000 ? cents : null;
  }

  function updateSummary() {
    const rawAmount = amountInput.value.trim();
    const total = parseCents(rawAmount);
    if (!rawAmount) {
      totalEl.textContent = "—";
      nowEl.textContent = "—";
      balanceEl.textContent = "—";
      noteEl.textContent = "Enter the full ticket price to preview the payment.";
      return;
    }

    if (total === null) {
      totalEl.textContent = "—";
      nowEl.textContent = "—";
      balanceEl.textContent = "—";
      noteEl.textContent = "Enter a valid price with up to two decimal places.";
      return;
    }

    totalEl.textContent = formatAmount(total);
    if (typeInput.value === "half") {
      if (total % 2 !== 0) {
        nowEl.textContent = "—";
        balanceEl.textContent = "—";
        noteEl.textContent = "This price cannot split evenly into cents for a half ticket.";
        return;
      }

      nowEl.textContent = formatAmount(total / 2);
      balanceEl.textContent = formatAmount(total / 2);
      noteEl.textContent = "The remaining balance must be paid before the ticket allows entry.";
      return;
    }

    nowEl.textContent = formatAmount(total);
    balanceEl.textContent = formatAmount(0);
    noteEl.textContent = "The full ticket price is collected now.";
  }

  amountInput.addEventListener("input", updateSummary);
  typeInput.addEventListener("change", updateSummary);
  updateSummary();
})();
