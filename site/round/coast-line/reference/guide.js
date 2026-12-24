// Save button, and only one planning note open at a time.
$(function () {
  $("#save").on("click", function () {
    var saved = $(this).attr("aria-pressed") === "true";
    $(this).attr("aria-pressed", String(!saved));
    $(this).text(saved ? "Save guide" : "Saved");
  });
  $(".plan summary").on("click", function () {
    var mine = $(this).parent();
    $(".plan details").not(mine).prop("open", false);
  });
});
