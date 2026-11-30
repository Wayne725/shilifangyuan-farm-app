const provisionalMealNumber = /^PM\d{8}[0-9A-F]{8}$/;

export function isProvisionalOrderNumber(orderNumber: string | null | undefined) {
  return Boolean(orderNumber && provisionalMealNumber.test(orderNumber));
}

export function displayOrderNumber(orderNumber: string) {
  return isProvisionalOrderNumber(orderNumber) ? "付款後產生編號" : orderNumber;
}
