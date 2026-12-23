// Old merged harness prompts remain available through explicit history selection.
export function usesUserMessages(run) {
  if (["queued", "running", "auditing"].includes(run?.status)) return true;
  const sides = ["with_box", "without_box"].map(key => run?.comparison?.[key]);
  if (sides.some(side => typeof side?.task?.task === "string"
    && typeof side?.task?.user_message !== "string")) return false;
  return typeof run?.comparison_template?.user_message === "string"
    || sides.some(side => typeof side?.task?.user_message === "string");
}
