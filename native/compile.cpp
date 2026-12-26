// Memory-bounded OSM compiler for driving. Keep geometry for distance, collapse
// non-junction shape vertices, and expand via-node turn restrictions into
// states.
#include "index.hpp"
#include "restrictions.hpp"
#include <bit>
#include <filesystem>
#include <iostream>
#include <memory>
#include <osmium/io/pbf_input.hpp>
#include <osmium/io/reader.hpp>
#include <string_view>
#include <unordered_map>
#include <unordered_set>

using namespace roads;
using namespace std::string_view_literals;
using Tags = osmium::TagList;
using U64 = uint64_t;
namespace fs = std::filesystem;
static std::string_view get(const Tags &tags, const char *name) {
  return tags.get_value_by_key(name, "");
}

// Two bits per potential OSM id, plus directory entries. A sparse index of
// allocated pages avoids reserving all missing IDs on a test extract.
class IdSet {
  static constexpr unsigned shift = 16, words = 1 << (shift - 6);
  struct Page {
    U64 bits[words]{};
    Id prefix[words / 4]{};
  };
  std::vector<std::unique_ptr<Page>> data;

public:
  bool insert(U64 id) {
    auto page = id >> shift;
    if (page >= data.size())
      data.resize(page + 1);
    if (!data[page])
      data[page] = std::make_unique<Page>();
    auto &word = data[page]->bits[(id >> 6) % words];
    auto bit = U64(1) << (id % 64);
    bool fresh = !(word & bit);
    word |= bit;
    return fresh;
  }
  Id index() {
    U64 count = 0;
    for (auto &page : data)
      if (page)
        for (unsigned i = 0; i < words; i++) {
          if (i % 4 == 0)
            page->prefix[i / 4] = count;
          count += std::popcount(page->bits[i]);
        }
    if (count >= invalid)
      throw std::runtime_error("Too many distinct IDs");
    return count;
  }
  Id find(U64 id) const {
    auto n = id >> shift;
    if (n >= data.size() || !data[n])
      return invalid;
    auto &p = *data[n];
    auto i = (id >> 6) % words;
    U64 bit = U64(1) << (id % 64);
    if (!(p.bits[i] & bit))
      return invalid;
    Id result = p.prefix[i / 4] + std::popcount(p.bits[i] & (bit - 1));
    for (auto j = i - i % 4; j < i; j++)
      result += std::popcount(p.bits[j]);
    return result;
  }
  void clear() { data.clear(); }
};

struct Way {
  Id id, size;
  uint8_t kind, forward, backward, flags;
  uint8_t estimated_forward, estimated_backward;
};
struct Rule {
  U64 from, to, via;
  bool only, uturn;
};
struct Record {
  Id tail;
  Arc edge;
};
static constexpr std::array classes = {
    "motorway"sv, "trunk"sv,        "primary"sv,     "secondary"sv,
    "tertiary"sv, "unclassified"sv, "residential"sv, "living_street"sv,
    "service"sv,  "road"sv,         "track"sv};
static constexpr std::array defaults = {100, 80, 65, 55, 50, 45,
                                        35,  10, 20, 30, 20};

static int parse_speed(std::string_view value) {
  // Unmarked numeric OSM limits are km/h. Bare national codes are unknown.
  while (value.starts_with(' '))
    value.remove_prefix(1);
  while (value.ends_with(' '))
    value.remove_suffix(1);
  if (value == "walk")
    return 5;
  if (value.empty())
    return 0;
  int speed = 0;
  while (!value.empty() && value.front() >= '0' && value.front() <= '9') {
    speed = 10 * speed + value.front() - '0';
    value.remove_prefix(1);
    if (speed > 200)
      return 0;
  }
  while (value.starts_with(' '))
    value.remove_prefix(1);
  if (value == "mph" || value == "MPH")
    speed = int(std::floor(speed * 1.609344));
  else if (!value.empty() && value != "km/h" && value != "kph")
    return 0;
  return speed <= 150 ? speed : 0;
}
// Treat every numeric conditional limit as active. The compiler does not
// interpret school hours, weather or variable signs.
static int lower_cap(int cap, std::string_view text) {
  while (!text.empty()) {
    auto delimiter = text.find(';');
    auto field = text.substr(0, delimiter);
    auto numeric = parse_speed(field.substr(0, field.find('@')));
    if (numeric && (!cap || cap > numeric))
      cap = numeric;
    if (delimiter == text.npos)
      break;
    text.remove_prefix(delimiter + 1);
  }
  return cap;
}
static bool denied(std::string_view access) {
  return access == "private" || access == "no" || access == "agricultural" ||
         access == "forestry" || access == "military" ||
         access == "emergency" || access == "delivery" || access == "permit" ||
         access == "residents";
}
static std::string_view car_access(const Tags &tags) {
  for (auto k : {"motorcar", "motor_vehicle", "vehicle", "access"}) {
    auto a = get(tags, k);
    if (!a.empty())
      return a;
  }
  return {};
}
static bool way_profile(const Tags &t, Way &w) {
  auto type = get(t, "highway");
  if (type.empty())
    return false;
  bool link = type.ends_with("_link");
  if (link)
    type.remove_suffix(5);
  auto it = std::find(classes.begin(), classes.end(), type);
  if (it == classes.end() || get(t, "area") == "yes")
    return false;
  auto access = car_access(t);
  // There is no address-level terminal access search. Omit local-only
  // ways rather than create through routes over them.
  if (denied(access) || access == "customers" || access == "destination")
    return false;
  if (type == "track" && access != "yes" && access != "permissive" &&
      get(t, "surface") != "paved")
    return false;
  if (type == "service" &&
      (get(t, "service") == "parking_aisle" ||
       get(t, "service") == "driveway" || get(t, "service") == "drive-through"))
    return false;
  if (!get(t, "motorcar:conditional").empty() ||
      !get(t, "vehicle:conditional").empty() ||
      !get(t, "motor_vehicle:conditional").empty() ||
      !get(t, "access:conditional").empty() ||
      !get(t, "oneway:conditional").empty())
    return false;
  auto dir = get(t, "oneway:motorcar");
  if (dir.empty())
    dir = get(t, "oneway:motor_vehicle");
  if (dir.empty())
    dir = get(t, "oneway");
  if (dir.empty() && (type == "motorway" || get(t, "junction") == "roundabout"))
    dir = "yes";
  if (dir == "reversible" || dir == "alternating")
    return false;
  w.kind = it - classes.begin();
  if (link)
    w.flags |= Link;
  if (get(t, "toll") == "yes")
    w.flags |= Toll;
  if (get(t, "service") == "alley")
    w.flags |= Local;
  auto speed = [&](bool reverse, uint8_t &estimated) {
    int value = lower_cap(
        0, get(t, reverse ? "maxspeed:backward" : "maxspeed:forward"));
    if (!value)
      value = lower_cap(0, get(t, "maxspeed"));
    if (!value) {
      estimated = Assumed;
      value = link ? std::min(45, defaults[w.kind]) : defaults[w.kind];
    }
    value = lower_cap(value, get(t, "maxspeed:motorcar"));
    value = lower_cap(value, get(t, "maxspeed:conditional"));
    return lower_cap(value, get(t, reverse ? "maxspeed:backward:conditional"
                                           : "maxspeed:forward:conditional"));
  };
  auto direction_allowed = [&](bool reverse) {
    for (auto k : {reverse ? "motorcar:backward" : "motorcar:forward",
                   reverse ? "motor_vehicle:backward" : "motor_vehicle:forward",
                   reverse ? "vehicle:backward" : "vehicle:forward",
                   reverse ? "access:backward" : "access:forward"}) {
      auto a = get(t, k);
      if (!a.empty())
        return !denied(a) && a != "destination" && a != "customers";
    }
    return true;
  };
  if (dir != "-1" && dir != "reverse" && direction_allowed(false))
    w.forward = speed(false, w.estimated_forward);
  if (dir != "true" && dir != "yes" && dir != "1" && direction_allowed(true))
    w.backward = speed(true, w.estimated_backward);
  return w.forward || w.backward;
}

static double power(const Tags &t, const char *key) {
  auto text = get(t, key);
  if (text.empty())
    return 0;
  char *end = nullptr;
  auto value = std::strtod(text.data(), &end);
  auto unit = std::string_view(end);
  if (unit.find("kW") == std::string_view::npos &&
      unit.find("KW") == std::string_view::npos && value > 1000)
    value /= 1000;
  return value >= 10 && value <= 1000 ? value : 0;
}
struct Charger {
  U64 id;
  double ccs, nacs, chademo;
};
static Charger charger(U64 id, const Tags &t) {
  return {id, power(t, "socket:type1_combo:output"),
          std::max(power(t, "socket:nacs:output"),
                   power(t, "socket:tesla_supercharger:output")),
          power(t, "socket:chademo:output")};
}
static bool is_charger(const Tags &t) {
  return get(t, "amenity") == "charging_station" && !denied(car_access(t));
}

class Compiler {
  IdSet used, split, ways_seen;
  std::vector<Rule> rules;
  std::vector<WaySequence> sequences;
  std::vector<Point> coords, points;
  std::vector<uint8_t> traits;
  std::vector<Id> remap, offsets;
  std::vector<Arc> arcs;
  std::unordered_map<U64, Charger> station_ways;
  size_t way_count = 0, omitted = 0, missing = 0;
  static constexpr uint8_t blocked = 128;
  std::ofstream chargers{"osm_stations.csv"};
  std::ofstream ways{"ways.tmp", std::ios::binary};
  std::ofstream records{"edges.tmp", std::ios::binary};
  void add_station(Charger c, Point p, bool way) {
    if (!c.ccs && !c.nacs && !c.chademo)
      return;
    chargers << (way ? "w" : "n") << c.id << ',' << p.y() << ',' << p.x() << ','
             << c.ccs << ',' << c.nacs << ',' << c.chademo << '\n';
  }
  void collect(const osmium::Way &w) {
    if (w.nodes().size() < 2)
      return;
    Way way{};
    auto id = w.positive_id();
    if (id >= invalid)
      throw std::runtime_error("OSM way ID exceeds 32 bits");
    if (is_charger(w.tags()))
      station_ways.emplace(w.nodes().front().positive_ref(),
                           charger(id, w.tags()));
    if (!way_profile(w.tags(), way) || !ways_seen.insert(id))
      return;
    way.id = id;
    way.size = w.nodes().size();
    way_count++;
    ways.write(reinterpret_cast<char *>(&way), sizeof way);
    for (auto &ref : w.nodes()) {
      U64 node = ref.positive_ref();
      if (!used.insert(node))
        split.insert(node);
      ways.write(reinterpret_cast<char *>(&node), sizeof node);
    }
    split.insert(w.nodes().front().positive_ref());
    split.insert(w.nodes().back().positive_ref());
  }
  void collect(const osmium::Relation &r) {
    auto &t = r.tags();
    if (get(t, "type") != "restriction")
      return;
    auto restriction = get(t, "restriction:motorcar");
    if (restriction.empty())
      restriction = get(t, "restriction:motor_vehicle");
    if (restriction.empty())
      restriction = get(t, "restriction");
    if (!restriction.starts_with("no_") && !restriction.starts_with("only_")) {
      if (!get(t, "restriction:conditional").empty())
        omitted++;
      return;
    }
    auto except = get(t, "except");
    if (except.find("motorcar") != except.npos ||
        except.find("motor_vehicle") != except.npos)
      return;
    std::vector<Id> from, to, via;
    U64 junction = 0;
    for (auto &member : r.members()) {
      std::string_view role = member.role();
      auto id = member.positive_ref();
      if (role == "via" && !junction &&
          member.type() == osmium::item_type::node)
        junction = id;
      else if (member.type() == osmium::item_type::way && id < invalid &&
               (role == "from" || role == "to" || role == "via"))
        (role == "from" ? from : (role == "to" ? to : via)).push_back(id);
      else {
        omitted++;
        return;
      }
    }
    if (from.empty() || to.empty() || (junction != 0) == !via.empty()) {
      omitted++;
      return;
    }
    bool only = restriction.starts_with("only_");
    for (Id a : from)
      for (Id b : to) {
        if (junction) {
          rules.push_back(
              {a, b, junction, only, restriction.ends_with("u_turn")});
          split.insert(junction);
        } else {
          WaySequence seq{{a}, only};
          seq.ways.insert(seq.ways.end(), via.begin(), via.end());
          seq.ways.push_back(b);
          sequences.push_back(std::move(seq));
        }
      }
  }
  void collect(const osmium::Node &n) {
    if (!n.location().valid())
      return;
    auto id = n.positive_id();
    Point p{n.location().y(), n.location().x()};
    auto &tags = n.tags();
    if (!tags.empty() && is_charger(tags))
      add_station(charger(id, tags), p, false);
    if (!station_ways.empty()) {
      auto it = station_ways.find(id);
      if (it != station_ways.end())
        add_station(it->second, p, true);
    }
    auto i = used.find(id);
    if (i == invalid)
      return;
    coords[i] = p;
    if (!tags.empty()) {
      auto barrier = get(tags, "barrier");
      if (denied(car_access(tags)) || barrier == "bollard" ||
          barrier == "block" || barrier == "bus_trap")
        traits[i] = blocked;
      else if (get(tags, "highway") == "traffic_signals")
        traits[i] = Signal;
    }
    auto j = split.find(id);
    if (j != invalid)
      points[j] = p;
  }
  void emit(const Way &w, Id from, Id to, double meters, bool reverse,
            uint8_t signals) {
    auto speed = reverse ? w.backward : w.forward;
    if (!speed)
      return;
    Id a = remap[from], b = remap[to];
    auto flags = w.flags | signals |
                 (reverse ? w.estimated_backward : w.estimated_forward);
    Record record{a,
                  {b, static_cast<Id>(std::ceil(10 * meters)), w.id, w.kind,
                   speed, static_cast<uint8_t>(flags), 0}};
    records.write(reinterpret_cast<char *>(&record), sizeof record);
    offsets[a + 1]++;
  }
  void compile_ways() {
    std::ifstream in("ways.tmp", std::ios::binary);
    in.exceptions(std::ios::badbit | std::ios::failbit);
    offsets.resize(points.size() + 1);
    for (size_t counter = 0; counter < way_count; counter++) {
      Way w;
      in.read(reinterpret_cast<char *>(&w), sizeof w);
      Id start = invalid;
      Point prev{};
      double meters = 0;
      uint8_t signals = 0;
      for (Id i = 0; i < w.size; i++) {
        U64 ref;
        in.read(reinterpret_cast<char *>(&ref), sizeof ref);
        auto j = used.find(ref);
        auto p = coords[j];
        if (traits[j] == blocked || (!p.lat && !p.lon)) {
          if (traits[j] != blocked)
            missing++;
          start = invalid;
          meters = 0;
          signals = 0;
          continue;
        }
        if (start != invalid)
          meters += distance(prev, p);
        signals |= traits[j];
        prev = p;
        auto to = split.find(ref);
        if (to != invalid) {
          if (start != invalid && start != to && meters > 0) {
            emit(w, start, to, meters, false, signals);
            emit(w, to, start, meters, true, signals);
          }
          start = to;
          meters = 0;
          signals = 0;
        }
      }
    }
    records.close();
    in.close();
    fs::remove("ways.tmp");
    used.clear();
    coords.clear();
    coords.shrink_to_fit();
    traits.clear();
    traits.shrink_to_fit();
    U64 count = 0;
    for (auto &d : offsets) {
      count += d;
      if (count >= invalid)
        throw std::runtime_error("Too many road arcs");
      d = count;
    }
    std::cerr << count << " directed arcs before turn expansion\n";
    arcs.reserve(count + rules.size() * 8 + sequences.size() * 16);
    arcs.resize(count);
    auto cursor = offsets;
    std::ifstream input("edges.tmp", std::ios::binary);
    input.exceptions(std::ios::badbit | std::ios::failbit);
    Record rec;
    for (U64 i = 0; i < count; i++) {
      input.read(reinterpret_cast<char *>(&rec), sizeof rec);
      arcs[cursor[rec.tail]++] = rec.edge;
    }
    input.close();
    fs::remove("edges.tmp");
  }
  void expand_turns() {
    // For each incoming approach affected by a via-node restriction,
    // clone the junction and retain only legal outgoing arcs.
    std::unordered_map<Id, std::vector<Rule>> by_node;
    for (auto r : rules) {
      auto j = split.find(r.via);
      if (j != invalid)
        by_node[remap[j]].push_back(r);
    }
    split.clear();
    remap.clear();
    remap.shrink_to_fit();
    std::vector<bool> restricted(points.size());
    for (auto &[u, rs] : by_node)
      restricted[u] = true;
    struct Clone {
      Id base, prev, via;
    };
    std::vector<Clone> clones;
    auto n = points.size();
    for (Id u = 0; u < n; u++)
      for (Id i = offsets[u]; i < offsets[u + 1]; i++) {
        auto &arc = arcs[i];
        if (!restricted[arc.head])
          continue;
        for (const auto &r : by_node.at(arc.head))
          if (r.from == arc.way) {
            clones.push_back({arc.head, u, arc.way});
            arc.head = n + clones.size() - 1;
            break;
          }
      }
    for (const auto &clone : clones) {
      points.push_back(points[clone.base]);
      for (Id i = offsets[clone.base]; i < offsets[clone.base + 1]; i++) {
        auto out = arcs[i];
        bool allow = true, has_only = false, only_match = false;
        Id next = out.head < n ? out.head : clones[out.head - n].base;
        for (const auto &r : by_node.at(clone.base))
          if (r.from == clone.via) {
            if (r.only) {
              has_only = true;
              only_match |=
                  r.to == out.way &&
                  (r.from != r.to || (r.uturn == (next == clone.prev)));
            } else if (r.to == out.way &&
                       (!r.uturn || r.from != r.to || next == clone.prev))
              allow = false;
          }
        if (allow && (!has_only || only_match))
          arcs.push_back(out);
      }
      if (arcs.size() >= invalid)
        throw std::runtime_error("Too many turn arcs");
      offsets.push_back(arcs.size());
    }
    std::vector<Id> bases;
    bases.reserve(clones.size());
    for (const auto &clone : clones)
      bases.push_back(clone.base);
    size_t skipped =
        TurnSequences().expand(sequences, points, offsets, arcs, bases);
    omitted += skipped;
    std::ofstream stats("graph.json");
    stats << "{\"version\":1,\"ways\":" << way_count << ",\"junctions\":" << n
          << ",\"turn_states\":" << points.size() - n
          << ",\"arcs\":" << arcs.size()
          << ",\"via_way_rules\":" << sequences.size() - skipped
          << ",\"unsupported_turns\":" << omitted
          << ",\"missing_refs\":" << missing << "}\n";
    stats.close();
  }

public:
  void run(const std::vector<std::string> &paths) {
    ways.exceptions(std::ios::badbit | std::ios::failbit);
    records.exceptions(std::ios::badbit | std::ios::failbit);
    chargers.exceptions(std::ios::badbit | std::ios::failbit);
    chargers.precision(10);
    chargers << "id,lat,lon,ccs,nacs,chademo\n";
    for (auto &path : paths) {
      std::cerr << "Indexing roads in " << path << "\n";
      osmium::io::Reader reader(path,
                                osmium::osm_entity_bits::way |
                                    osmium::osm_entity_bits::relation,
                                osmium::io::read_meta::no);
      while (auto b = reader.read()) {
        for (auto &w : b.select<osmium::Way>())
          collect(w);
        for (auto &r : b.select<osmium::Relation>())
          collect(r);
      }
      reader.close();
    }
    ways.close();
    ways_seen.clear();
    auto count = used.index(), junctions = split.index();
    if (!count)
      throw std::runtime_error("No public driving ways");
    std::cerr << way_count << " ways; " << count << " vertices; " << junctions
              << " junctions\n";
    coords.resize(count);
    traits.resize(count);
    points.resize(junctions);
    for (auto &path : paths) {
      std::cerr << "Reading coordinates from " << path << "\n";
      osmium::io::Reader reader(path, osmium::osm_entity_bits::node,
                                osmium::io::read_meta::no);
      while (auto b = reader.read())
        for (auto &node : b.select<osmium::Node>())
          collect(node);
      reader.close();
    }
    chargers.close();
    station_ways.clear();
    // Keep nearby junctions together for small query working sets.
    std::cerr << "Ordering by geographic tile\n";
    {
      std::vector<U64> order;
      order.reserve(junctions);
      remap.resize(junctions);
      for (Id i = 0; i < junctions; i++)
        order.push_back((U64(points[i].tile()) << 32) | i);
      std::sort(order.begin(), order.end());
      std::vector<Point> sorted(junctions);
      for (Id i = 0; i < junctions; i++) {
        Id j = Id(order[i]);
        remap[j] = i;
        sorted[i] = points[j];
      }
      points.swap(sorted);
    }
    std::cerr << "Compressing geometry\n";
    compile_ways();
    expand_turns();
    save("points.bin", points);
    save("offsets.bin", offsets);
    save("arcs.bin", arcs);
    std::cerr << "Indexing reverse arcs and connected components\n";
    Reverse reverse(offsets, arcs);
    save("reverse.bin", reverse.edges);
    save("reverse_offsets.bin", reverse.ptr);
    save("components.bin", reverse.component_sizes(offsets, arcs));
    std::cerr << "Graph complete.\n";
  }
};
int main(int argc, char **argv) {
  if (argc < 3) {
    std::cerr << "usage: compile DIRECTORY FILE.pbf [... ]\n";
    return 2;
  }
  try {
    std::vector<std::string> paths;
    for (int i = 2; i < argc; i++)
      paths.push_back(fs::absolute(argv[i]));
    fs::create_directories(argv[1]);
    fs::current_path(argv[1]);
    Compiler().run(paths);
  } catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
