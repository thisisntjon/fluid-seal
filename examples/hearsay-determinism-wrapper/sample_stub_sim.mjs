// Self-contained MIT test stub matching Hearsay's exported ES-module surface
// (including stateful Rng, World, ledgers with hops===0 sightings, and Map _asked)
// so offline unit tests and fresh-venv wheel verification exercise real save/reload
// checkpoints and epistemic checks with zero network calls.

const IDS = ['alice', 'bram', 'cora', 'dax', 'erin', 'finn'];

export const C = {
  ids: () => [...IDS],
};

export class Rng {
  constructor(seed = 1) {
    this.state = seed >>> 0;
  }

  next_u32() {
    this.state = (this.state + 0x6d2b79f5) >>> 0;
    let t = this.state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t = (t ^ (t + Math.imul(t ^ (t >>> 7), t | 61))) >>> 0;
    return (t ^ (t >>> 14)) >>> 0;
  }

  below(n) {
    return n <= 0 ? 0 : this.next_u32() % n;
  }
}

export class World {
  constructor(seed) {
    this.seed_value = seed;
    this._plan_rng = new Rng(seed ^ 0x11111111);
    this._witch_rng = new Rng(seed ^ 0x22222222);
    this._director_rng = new Rng(seed ^ 0x33333333);
    this._sight_rng = new Rng(seed ^ 0x44444444);

    const witchIdx = this._witch_rng.below(IDS.length);
    this.witch = IDS[witchIdx];
    this.nights_done = 1;
    this.weather = ['clear'];
    this.events = [{ id: 1, night: 0, kind: 'weather', weather: 'clear' }];
    this.hexes = [
      {
        victim: IDS[(witchIdx + 1) % IDS.length],
        slot: 0,
        seen_by: [], // unwitnessed secret action
      },
    ];
    this.ledgers = {};
    for (const id of IDS) {
      this.ledgers[id] = [];
    }
    this.lies = [];
    this.threats = [];
  }
}

export class Game {
  constructor(seed) {
    this.world = new World(seed);
    this.day = 0;
    this.phase = 'day';
    this.questions_left = 5;
    this.transcript = [];
    this.notebook = [];
    this.leaks = 0;
    this.accused = '';
    this.reveal = {};
    this._told_today = [];
    this._asked = new Map();
  }

  can_ask(_id) {
    return true;
  }

  ask(id, qt, arg) {
    const key = `${id}|${qt}|${arg}`;
    this._asked.set(key, true);
    this.world.events.push({ id: this.world.events.length + 1, kind: 'ask', who: id, qt, arg });
  }

  end_day() {
    this.day += 1;
    const night = this.world.nights_done;
    this.world.nights_done += 1;
    // Advance multiple PRNG streams on every post-checkpoint night so dropped PRNG state diverges
    const slot = this.world._witch_rng.below(4);
    const nonWitch = IDS.filter((x) => x !== this.world.witch);
    const wit = nonWitch[this.world._sight_rng.below(nonWitch.length)];
    const weatherPick = ['clear', 'fog', 'rain'][this.world._director_rng.below(3)];
    const planRoll = this.world._plan_rng.below(100);
    this.world.weather.push(weatherPick);
    this.world.hexes.push({
      victim: wit,
      slot,
      seen_by: [wit], // witnessed secret action
    });
    this.world.ledgers[wit].push({
      kind: 'saw_pass',
      subject: this.world.witch,
      place: 'square',
      night,
      slot,
      event: this.world.events.length + 1,
      source: wit,
      via: wit,
      hops: 0,
      learned_day: this.day,
    });
    this.world.events.push({
      id: this.world.events.length + 1,
      night,
      kind: 'hex',
      slot,
      witness: wit,
      plan_roll: planRoll,
    });
  }

  accuse(id) {
    this.accused = id;
    this.reveal = { share: `${this.world.seed_value}:${id}:${this.world.witch}:${this.world.weather.join(',')}` };
  }
}

export const Speech = {
  answer(world, id, _qt, night) {
    const hits = (world.ledgers[id] || []).filter((e) => e.night === night && e.hops === 0);
    return {
      lines: [
        {
          text: hits.length > 0 ? 'I saw movement.' : 'Saw nothing.',
          claims: hits.map((e) => ({ who: id, night: e.night, slot: e.slot, valid: true })),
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
