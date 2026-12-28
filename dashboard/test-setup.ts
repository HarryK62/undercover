// jsdom has no modal dialogs yet, so the tests open and close them by hand.
HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
