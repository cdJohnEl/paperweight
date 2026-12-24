// Start group tabs, shirt price and the entry check.
$(function () {
  $("[role=tab]").on("click", function () {
    $("[role=tab]").attr("aria-selected", "false");
    $(this).attr("aria-selected", "true");
    $(".wave").prop("hidden", true);
    $("#wave-" + $(this).data("wave")).prop("hidden", false);
  });
  $("#shirt").on("change", function () {
    $("#fee").text(this.checked ? "₦10,500" : "₦6,000");
  });
  $("#check").on("click", function () {
    var name = $.trim($("#runner").val());
    $("#reply").text(name ? "Looks good, " + name + "." : "Add the name for your bib first.");
  });
});
