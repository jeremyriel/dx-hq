// Small geodesy helpers shared by map / lab.
const R = 6371;
const rad = d => d * Math.PI / 180, deg = r => r * 180 / Math.PI;
export function dist(lat1, lon1, lat2, lon2) {
  const dp = rad(lat2 - lat1), dl = rad(lon2 - lon1);
  const a = Math.sin(dp / 2) ** 2 + Math.cos(rad(lat1)) * Math.cos(rad(lat2)) * Math.sin(dl / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
}
export function bearing(lat1, lon1, lat2, lon2) {
  const y = Math.sin(rad(lon2 - lon1)) * Math.cos(rad(lat2));
  const x = Math.cos(rad(lat1)) * Math.sin(rad(lat2)) - Math.sin(rad(lat1)) * Math.cos(rad(lat2)) * Math.cos(rad(lon2 - lon1));
  return (deg(Math.atan2(y, x)) + 360) % 360;
}
export function maiden(lat, lon) {
  lon += 180; lat += 90;
  const A = 'A'.charCodeAt(0), a = 'a'.charCodeAt(0);
  return String.fromCharCode(A + Math.floor(lon / 20), A + Math.floor(lat / 10)) +
    Math.floor((lon % 20) / 2) + Math.floor(lat % 10) +
    String.fromCharCode(a + Math.floor((lon % 2) * 12), a + Math.floor((lat % 1) * 24));
}
export function subsolar(date = new Date()) {
  const jd = date.getTime() / 86400000 + 2440587.5, n = jd - 2451545.0;
  const L = (280.46 + 0.9856474 * n) % 360, g = rad((357.528 + 0.9856003 * n) % 360);
  const lam = rad(L + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)), eps = rad(23.439 - 0.0000004 * n);
  const dec = Math.asin(Math.sin(eps) * Math.sin(lam));
  const ra = Math.atan2(Math.cos(eps) * Math.sin(lam), Math.cos(lam));
  const gmst = (280.46061837 + 360.98564736629 * n) % 360;
  return [deg(dec), ((deg(ra) - gmst + 540) % 360) - 180];
}
export function zenith(lat, lon, date) {
  const [sl, so] = subsolar(date);
  const c = Math.sin(rad(lat)) * Math.sin(rad(sl)) + Math.cos(rad(lat)) * Math.cos(rad(sl)) * Math.cos(rad(lon - so));
  return deg(Math.acos(Math.max(-1, Math.min(1, c))));
}
