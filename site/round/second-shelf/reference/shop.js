// Bag counter and item filter.
$(function () {
  var inBag = 0;

  $(".add").on("click", function () {
    var button = $(this);
    if (button.hasClass("done")) {
      return;
    }
    inBag = inBag + 1;
    $("#count").text(inBag);
    button.addClass("done").text("In your bag");
  });

  $(".filters button").on("click", function () {
    var kind = $(this).data("show");
    $(".filters button").attr("aria-pressed", "false");
    $(this).attr("aria-pressed", "true");
    $(".grid li").each(function () {
      var show = kind === "all" || $(this).data("kind") === kind;
      $(this).prop("hidden", !show);
    });
  });
});
