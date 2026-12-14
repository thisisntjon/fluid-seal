// Self-contained MIT test stub matching Hearsay's exported ES-module surface
// so offline unit tests and fresh-venv wheel verification run with zero network calls.

const IDS = ['alice', 'bram', 'cora', 'dax', 'erin', 'finn'];

export const C = {
  ids: () => [...IDS],
};

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export class Game {
  constructor(seed) {
    this._rng = mulberry32(seed);
    this.day = 0;
    const witchIdx = Math.floor(this._rng() * IDS.length);
    const witch = IDS[witchIdx];
    this.world = {
      seed_value: seed,
      witch,
      nights_done: 1,
      weather: ['clear'],
      events: [{ id: 1, night: 0, kind: 'weather', weather: 'clear' }],
      hexes: [
        {
          victim: IDS[(witchIdx + 1) % IDS.length],
          slot: 0,
          seen_by: [], // unwitnessed secret action
        },
      ],
      lies: [],
      threats: [],
    };
    this.reveal = null;
  }

  can_ask(_id) {
    return true;
  }

  ask(id, qt, arg) {
    this.world.events.push({ id: this.world.events.length + 1, kind: 'ask', who: id, qt, arg });
  }

  end_day() {
    this.day += 1;
    this.world.nights_done += 1;
    const wit = IDS.find((x) => x !== this.world.witch);
    this.world.hexes.push({
      victim: wit,
      slot: this.day,
      seen_by: [wit], // witnessed secret action
    });
    this.world.events.push({ id: this.world.events.length + 1, night: this.day, kind: 'hex' });
  }

  accuse(id) {
    this.reveal = { share: `${this.world.seed_value}:${id}:${this.world.witch}` };
  }
}

export const Speech = {
  answer(world, id, _qt, night) {
    const witnessed = world.hexes.some((h) => (h.seen_by || []).includes(id));
    return {
      lines: [
        {
          text: witnessed ? 'I saw movement.' : 'Saw nothing.',
          claims: witnessed ? [{ who: id, night, valid: true }] : [],
        },
      ],
    };
  },
};

export const Verifier = {
  check(_world, _id, claim) {
    return Boolean(claim && claim.valid === true);
  },
};
