/* PhotoStudio IS — Interactive UI helpers (booking calculator, schedule grid, UX guards) */

document.addEventListener("DOMContentLoaded", () => {
  // 1. Destructive / confirm dialogs on forms with data-confirm
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (e) => {
      const msg = form.getAttribute("data-confirm");
      if (msg && !window.confirm(msg)) {
        e.preventDefault();
      }
    });
  });

  // 2. Loading state on submit buttons for better UX
  document.querySelectorAll("form.ps-loading-form").forEach((form) => {
    form.addEventListener("submit", () => {
      const btn = form.querySelector('button[type="submit"], input[type="submit"]');
      if (btn && !btn.disabled) {
        btn.disabled = true;
        if (btn.tagName === "BUTTON") {
          btn.dataset.originalText = btn.innerHTML;
          btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" role="status"></span>Обработка...';
        }
      }
    });
  });

  // 3. Auto-dismiss gentle info/success alerts after 6s
  setTimeout(() => {
    document.querySelectorAll(".alert-dismissible.ps-auto-hide").forEach((el) => {
      if (window.bootstrap && window.bootstrap.Alert) {
        window.bootstrap.Alert.getOrCreateInstance(el).close();
      }
    });
  }, 6000);

  // 4. Studio Detail: Interactive Schedule Grid + Live Cost Calculator + Confirm Modal
  const bookingRoot = document.getElementById("booking-app");
  if (!bookingRoot) return;

  const studioId = bookingRoot.dataset.studioId;
  const hourlyRate = parseFloat(bookingRoot.dataset.hourlyRate || "0");
  const hasMakeup = bookingRoot.dataset.hasMakeup === "1";
  const makeupFee = parseFloat(bookingRoot.dataset.makeupFee || "0");
  let equipmentPrices = {};
  let equipmentNames = {};
  try {
    equipmentPrices = JSON.parse(bookingRoot.dataset.equipmentPrices || "{}");
    equipmentNames = JSON.parse(bookingRoot.dataset.equipmentNames || "{}");
  } catch (err) {
    equipmentPrices = {};
    equipmentNames = {};
  }

  const dateInput = document.getElementById("booking_date");
  const startSelect = document.getElementById("start_hour");
  const durationInput = document.getElementById("duration_hours");
  const makeupCheck = document.getElementById("needs_makeup_room");
  const eqRowsContainer = document.getElementById("equipment-rows");
  const eqRowTemplate = document.getElementById("eq-row-template");
  const addEqBtn = document.getElementById("btn-add-eq-row");
  const slotsContainer = document.getElementById("slots-grid");
  const slotStatusLabel = document.getElementById("slots-date-label");

  const breakdownStudio = document.getElementById("bd-studio");
  const breakdownMakeupRow = document.getElementById("bd-makeup-row");
  const breakdownMakeup = document.getElementById("bd-makeup");
  const breakdownEqRow = document.getElementById("bd-eq-row");
  const breakdownEq = document.getElementById("bd-eq");
  const breakdownTotal = document.getElementById("bd-total");
  const durationHint = document.getElementById("bd-duration-hint");

  const formatRub = (num) => {
    return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 }).format(num) + " ₽";
  };

  let busyHours = new Set();

  function parseHour(hhmm) {
    if (!hhmm) return 0;
    const parts = hhmm.split(":");
    return parseInt(parts[0], 10);
  }

  function renderSlots() {
    if (!slotsContainer) return;
    const selectedStart = parseInt(startSelect ? startSelect.value : "10", 10);
    const dur = Math.max(1, Math.min(12, parseInt(durationInput ? durationInput.value : "2", 10) || 1));
    const selectedEnd = selectedStart + dur;

    const now = new Date();
    const todayStr = now.toISOString().slice(0, 10);
    const isToday = dateInput && dateInput.value === todayStr;

    let html = "";
    for (let h = 8; h <= 22; h++) {
      const label = `${String(h).padStart(2, "0")}:00`;
      const isBusy = busyHours.has(h);
      const isPast = isToday && h <= now.getHours();
      const isSelected = !isBusy && !isPast && h >= selectedStart && h < selectedEnd;

      let cls = "ps-slot";
      if (isBusy) cls += " busy";
      else if (isPast) cls += " past";
      else if (isSelected) cls += " selected";
      else cls += " free";

      const title = isBusy ? "Занято" : isPast ? "Прошедшее время" : `Выбрать начало ${label}`;
      html += `<button type="button" class="${cls}" data-hour="${h}" title="${title}" ${isBusy || isPast ? "disabled" : ""}>${label}</button>`;
    }
    slotsContainer.innerHTML = html;

    slotsContainer.querySelectorAll(".ps-slot:not(:disabled)").forEach((btn) => {
      btn.addEventListener("click", () => {
        const h = parseInt(btn.dataset.hour, 10);
        if (startSelect) {
          startSelect.value = String(h);
          updateBreakdown();
          renderSlots();
        }
      });
    });
  }

  async function loadSchedule(dateStr) {
    if (!studioId || !dateStr || !slotsContainer) return;
    if (slotStatusLabel) slotStatusLabel.textContent = dateStr.split("-").reverse().join(".");
    try {
      const res = await fetch(`/api/studios/${studioId}/schedule?date=${encodeURIComponent(dateStr)}`);
      if (!res.ok) return;
      const data = await res.json();
      busyHours = new Set();
      (data.busy_slots || []).forEach((slot) => {
        const s = parseHour(slot.start);
        let e = parseHour(slot.end);
        if (slot.end === "24:00") e = 24;
        for (let h = s; h < e; h++) busyHours.add(h);
      });
      renderSlots();
    } catch (err) {
      // keep existing grid if offline
    }
  }

  function updateBreakdown() {
    const startH = parseInt(startSelect ? startSelect.value : "10", 10);
    const dur = Math.max(1, Math.min(12, parseInt(durationInput ? durationInput.value : "2", 10) || 1));
    const endH = startH + dur;

    const studioCost = hourlyRate * dur;
    const useMakeup = Boolean(hasMakeup && makeupCheck && makeupCheck.checked);
    const makeupCost = useMakeup ? makeupFee : 0;

    let eqCost = 0;
    const eqSummaryParts = [];
    if (eqRowsContainer) {
      eqRowsContainer.querySelectorAll(".ps-eq-row").forEach((row) => {
        const sel = row.querySelector(".eq-select");
        const qtyInp = row.querySelector(".eq-qty");
        const eqId = sel ? sel.value : "0";
        const eqQty = Math.max(1, Math.min(10, parseInt(qtyInp ? qtyInp.value : "1", 10) || 1));
        if (eqId && eqId !== "0") {
          const lineCost = parseFloat(equipmentPrices[eqId] || "0") * dur * eqQty;
          eqCost += lineCost;
          eqSummaryParts.push(`${equipmentNames[eqId] || "Оборудование"} ×${eqQty}`);
        }
      });
    }

    const total = studioCost + makeupCost + eqCost;

    if (durationHint) {
      const endLabel = endH <= 23 ? `${String(endH).padStart(2, "0")}:00` : `${String(endH).padStart(2, "0")}:00 (вне графика!)`;
      durationHint.textContent = `${String(startH).padStart(2, "0")}:00 – ${endLabel} (${dur} ч.)`;
      durationHint.classList.toggle("text-danger", endH > 23);
    }
    if (breakdownStudio) breakdownStudio.textContent = formatRub(studioCost);
    if (breakdownMakeupRow) breakdownMakeupRow.classList.toggle("d-none", !useMakeup);
    if (breakdownMakeup) breakdownMakeup.textContent = formatRub(makeupCost);
    if (breakdownEqRow) breakdownEqRow.classList.toggle("d-none", eqCost <= 0);
    if (breakdownEq) breakdownEq.textContent = formatRub(eqCost);
    if (breakdownTotal) breakdownTotal.textContent = formatRub(total);

    return {
      date: dateInput ? dateInput.value : "",
      time: `${String(startH).padStart(2, "0")}:00 – ${String(endH).padStart(2, "0")}:00 (${dur} ч.)`,
      makeup: useMakeup ? `Да (+${formatRub(makeupCost)})` : "Нет",
      equipment: eqSummaryParts.length > 0 ? `${eqSummaryParts.join(", ")} (+${formatRub(eqCost)})` : "Не выбрано",
      total: formatRub(total),
    };
  }

  function refreshEqRemoveButtons() {
    if (!eqRowsContainer) return;
    const rows = eqRowsContainer.querySelectorAll(".ps-eq-row");
    rows.forEach((row) => {
      const btn = row.querySelector(".ps-eq-remove");
      if (btn) btn.disabled = rows.length <= 1;
    });
  }

  function bindEqRowEvents(row) {
    const sel = row.querySelector(".eq-select");
    const qty = row.querySelector(".eq-qty");
    const rm = row.querySelector(".ps-eq-remove");
    [sel, qty].forEach((el) => {
      if (el) {
        el.addEventListener("input", updateBreakdown);
        el.addEventListener("change", updateBreakdown);
      }
    });
    if (rm) {
      rm.addEventListener("click", () => {
        if (eqRowsContainer && eqRowsContainer.querySelectorAll(".ps-eq-row").length > 1) {
          row.remove();
          refreshEqRemoveButtons();
          updateBreakdown();
        }
      });
    }
  }

  if (eqRowsContainer) {
    eqRowsContainer.querySelectorAll(".ps-eq-row").forEach(bindEqRowEvents);
    refreshEqRemoveButtons();
  }

  if (addEqBtn && eqRowsContainer && eqRowTemplate) {
    addEqBtn.addEventListener("click", () => {
      if (eqRowsContainer.querySelectorAll(".ps-eq-row").length >= 8) return;
      const clone = eqRowTemplate.content.cloneNode(true);
      const newRow = clone.querySelector(".ps-eq-row");
      eqRowsContainer.appendChild(clone);
      bindEqRowEvents(newRow);
      refreshEqRemoveButtons();
      updateBreakdown();
    });
  }

  [startSelect, durationInput, makeupCheck].forEach((el) => {
    if (el) {
      el.addEventListener("input", () => {
        updateBreakdown();
        renderSlots();
      });
      el.addEventListener("change", () => {
        updateBreakdown();
        renderSlots();
      });
    }
  });

  if (dateInput) {
    dateInput.addEventListener("change", () => {
      loadSchedule(dateInput.value);
      updateBreakdown();
    });
    loadSchedule(dateInput.value);
  }

  updateBreakdown();

  // Confirmation modal before final submit
  const openConfirmBtn = document.getElementById("btn-open-booking-confirm");
  const bookingForm = document.getElementById("booking-form");
  const confirmModalEl = document.getElementById("bookingConfirmModal");
  const finalSubmitBtn = document.getElementById("btn-confirm-booking-submit");

  if (openConfirmBtn && bookingForm && confirmModalEl && window.bootstrap) {
    const modal = new window.bootstrap.Modal(confirmModalEl);
    openConfirmBtn.addEventListener("click", () => {
      if (!bookingForm.reportValidity()) return;
      const summary = updateBreakdown();
      const setText = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = val;
      };
      setText("confirm-date", summary.date);
      setText("confirm-time", summary.time);
      setText("confirm-makeup", summary.makeup);
      setText("confirm-equipment", summary.equipment);
      setText("confirm-total", summary.total);
      modal.show();
    });

    if (finalSubmitBtn) {
      finalSubmitBtn.addEventListener("click", () => {
        finalSubmitBtn.disabled = true;
        finalSubmitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2"></span>Оформляем...';
        bookingForm.submit();
      });
    }
  }
});
