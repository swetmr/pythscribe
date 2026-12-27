// Compact little-endian columns, in nyc_common.TRIP_WIRE order.
export function decodeTrips(buffer, n) {
  if (buffer.byteLength !== 11 * n) throw new Error("Unexpected trip data size");
  const u16 = (column) => new Uint16Array(buffer, 2 * n * column, n);
  const u8 = (column) => new Uint8Array(buffer, n * (8 + column), n);
  return {n, cents: u16(0), seconds: u16(1), fareCents: u16(2), pickup: u16(3),
          hour: u8(0), weekday: u8(1), rate: u8(2)};
}

export function fareArrays(trips) {
  const miles = new Float64Array(trips.n), minutes = new Float64Array(trips.n);
  for (let i = 0; i < trips.n; i++) {
    miles[i] = trips.cents[i] / 100;
    minutes[i] = trips.seconds[i] / 60;
  }
  return [miles, minutes, new Float64Array(trips.hour), new Float64Array(trips.weekday),
          new Float64Array(trips.rate), new Float64Array(trips.pickup)];
}

export function trainingArrays(trips, mu, sd) {
  const d = mu.length, x = new Float64Array(trips.n * d), y = new Float64Array(trips.n);
  for (let i = 0; i < trips.n; i++) {
    const row = i * d, p = trips.pickup[i];
    x[row] = (trips.cents[i] / 100 - mu[0]) / sd[0];
    x[row + 1] = (trips.seconds[i] / 60 - mu[1]) / sd[1];
    x[row + 2] = (trips.hour[i] - mu[2]) / sd[2];
    x[row + 3] = (trips.weekday[i] - mu[3]) / sd[3];
    x[row + 4] = (Number(p === 132 || p === 138) - mu[4]) / sd[4];
    y[i] = trips.fareCents[i] / 100;
  }
  return {x, y};
}
