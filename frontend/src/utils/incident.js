export function validateIncidentRequest(form) {
  const errors = {};
  if (!form.description?.trim()) errors.description = "Describe the incident symptoms.";
  if (form.start_time && Number.isNaN(new Date(form.start_time).getTime())) {
    errors.start_time = "Enter a valid start time.";
  }
  if (form.end_time && Number.isNaN(new Date(form.end_time).getTime())) {
    errors.end_time = "Enter a valid end time.";
  }
  if (!errors.start_time && !errors.end_time && form.start_time && form.end_time
      && new Date(form.start_time) > new Date(form.end_time)) {
    errors.end_time = "End time must be after the start time.";
  }
  if (form.additional_context && typeof form.additional_context !== "string"
      && (typeof form.additional_context !== "object" || Array.isArray(form.additional_context))) {
    errors.additional_context = "Additional context must be a JSON object.";
  }
  return errors;
}

export function toIncidentRequest(form) {
  const errors = validateIncidentRequest(form);
  if (Object.keys(errors).length) return { errors, payload: null };

  const payload = {
    description: form.description.trim(),
  };
  if (form.affected_service?.trim()) payload.affected_service = form.affected_service.trim();
  if (form.environment?.trim()) payload.environment = form.environment.trim();
  if (form.severity) payload.severity = form.severity;
  if (form.start_time) payload.start_time = new Date(form.start_time).toISOString();
  if (form.end_time) payload.end_time = new Date(form.end_time).toISOString();
  if (form.additional_context && typeof form.additional_context === "object") {
    payload.additional_context = form.additional_context;
  } else if (form.additional_context?.trim()) {
    payload.additional_context = { notes: form.additional_context.trim() };
  }
  return { errors, payload };
}
