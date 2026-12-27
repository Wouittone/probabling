// Fixed additive shortest paths and exact access to a given path. Non-additive
// battery, charging, risk and time-of-day decisions live in Python.
#include "index.hpp"
#include <pybind11/numpy.h>
#include <pybind11/stl.h>
#include <memory>
#include <optional>
#include <queue>
#include <unordered_map>
#include <unordered_set>

namespace py = pybind11;
using namespace roads;
using U32 = py::array_t<Id, py::array::c_style>;
using I32 = py::array_t<int32_t, py::array::c_style>;
using F64 = py::array_t<double, py::array::c_style>;
constexpr double inf = std::numeric_limits<double>::infinity();

// A table may describe just one quantity (e.g. zero delay on a free
// road). A search metric also needs a strictly positive lower bound.
struct Coefficients {
  const double *table;
  int stride;
  explicit Coefficients(const F64 &cost) : table(cost.data()) {
    constexpr int entries = 11 * 151 * 32;
    stride = cost.size() / entries;
    if ((stride != 2 && stride != 5) || cost.size() != entries * stride)
      throw std::invalid_argument("Invalid metric shape");
  }
  std::pair<double, double> rates(const Arc &arc) const {
    auto i = stride * ((arc.road * 151 + arc.speed) * 32 + arc.flags);
    double per_km = table[i];
    if (stride == 5 && arc.grade)
      per_km += std::max(-table[i + 4],
                         arc.grade * table[i + (arc.grade > 0 ? 2 : 3)]);
    return {per_km, table[i + 1]};
  }
};

struct Metric : Coefficients {
  double minimum = inf;
  explicit Metric(const F64 &cost) : Coefficients(cost) {
    for (py::ssize_t i = 0; i < cost.size(); i += stride) {
      for (int j = 0; j < stride; j++)
        if (!std::isfinite(table[i + j]) || table[i + j] < 0)
          throw std::invalid_argument("Negative or nonfinite metric");
      // The maximum downhill credit also bounds the A* potential.
      double low = table[i] - (stride == 5 ? table[i + 4] : 0.);
      if (low <= 0)
        throw std::invalid_argument("Metric must remain positive per km");
      minimum = std::min(minimum, low);
    }
  }
  double weight(const Arc &arc) const {
    auto [per_km, fixed] = rates(arc);
    return per_km * arc.decimeters * 0.0001 + fixed;
  }
};

struct Label {
  double cost = inf;
  Id parent = invalid, arc = invalid;
};
// Junctions are in spatial order. A short query usually touches a small
// fraction of the label pages. Allocate each page once, on first use.
class Labels {
  static constexpr unsigned shift = 10, count = 1 << shift;
  std::vector<std::unique_ptr<Label[]>> pages;

public:
  explicit Labels(size_t n) : pages((n + count - 1) / count) {}
  Label &operator[](Id u) {
    auto &page = pages[u >> shift];
    if (!page)
      page = std::make_unique<Label[]>(count);
    return page[u % count];
  }
  const Label &operator[](Id u) const {
    static const Label untouched{};
    const auto &page = pages[u >> shift];
    return page ? page[u % count] : untouched;
  }
};
struct Entry {
  double key;
  Id node;
  double cost;
  bool operator<(const Entry &rhs) const {
    return key != rhs.key ? key > rhs.key : node > rhs.node;
  }
};
struct Side {
  Labels labels;
  std::vector<Id> touched;
  std::priority_queue<Entry> pq;
  explicit Side(size_t n) : labels(n) {}
  double cost(Id u) const { return labels[u].cost; }
  void reset() {
    for (Id u : touched)
      labels[u] = {};
    touched.clear();
    pq = {};
  }
  void push(Id node, Id parent, Id arc, double cost, double key) {
    if (labels[node].cost == inf)
      touched.push_back(node);
    labels[node] = {cost, parent, arc};
    pq.push({key, node, cost});
  }
  // With simultaneous path sources, each root's parent encodes its index.
  Id trace(Id v, std::vector<Id> &edges) const {
    while (labels[v].arc != invalid) {
      edges.push_back(labels[v].arc);
      v = labels[v].parent;
    }
    return labels[v].parent;
  }
};

// Return two directed costs per candidate in caller order. Materializing
// the paths here would duplicate long common prefixes for thousands of sites.
F64 through_costs(const Side &out, const Side &in,
                  const std::vector<Id> &sites) {
  F64 result({static_cast<py::ssize_t>(sites.size()), py::ssize_t{2}});
  double *row = result.mutable_data();
  for (Id u : sites) {
    *row++ = out.cost(u);
    *row++ = in.cost(u);
  }
  return result;
}

#include "range.hpp"
#include "landmarks.hpp"

class Graph {
  friend class Shortcuts;
  I32 points_;
  U32 offsets_, arcs_, revptr_, rev_, component_;
  const Point *points;
  const Id *ptr, *revptr, *components;
  const Arc *edges;
  const Incoming *rev;
  Id n, real;
  Side front, back;
  void check(Id u) const {
    if (u >= n)
      throw std::out_of_range("Bad vertex");
  }
  template <class Fn> void neighbors(Id u, bool backwards, Fn visit) const {
    if (backwards) {
      for (Id i = revptr[u]; i < revptr[u + 1]; i++)
        visit(rev[i].tail, rev[i].id);
    } else {
      for (Id i = ptr[u]; i < ptr[u + 1]; i++)
        visit(edges[i].head, i);
    }
  }
  void from_path(const Metric &metric, const std::vector<Id> &nodes,
                 bool backwards, double budget,
                 std::unordered_set<Id> *pending = nullptr) {
    Side &side = backwards ? back : front;
    side.reset();
    for (Id i = 0; i < nodes.size(); i++) {
      auto u = nodes[i];
      if (side.labels[u].cost > 0)
        side.push(u, i, invalid, 0, 0);
    }
    while (!side.pq.empty()) {
      auto [key, u, cost] = side.pq.top();
      side.pq.pop();
      if (cost != side.labels[u].cost)
        continue;
      if (pending && pending->erase(u) && pending->empty())
        break;
      neighbors(u, backwards, [&](Id v, Id arc) {
        auto d = cost + metric.weight(edges[arc]);
        if (d <= budget && d < side.labels[v].cost)
          side.push(v, u, arc, d, d);
      });
    }
  }

public:
  Graph(I32 points, U32 offsets, U32 arcs, U32 revptr, U32 rev, U32 components,
        Id real)
      : points_(points), offsets_(offsets), arcs_(arcs), revptr_(revptr),
        rev_(rev), component_(components),
        points(reinterpret_cast<const Point *>(points.data())),
        ptr(offsets.data()), revptr(revptr.data()),
        components(components.data()),
        edges(reinterpret_cast<const Arc *>(arcs.data())),
        rev(reinterpret_cast<const Incoming *>(rev.data())),
        n(points.size() / 2), real(real), front(n), back(n) {
    if (!n || real > n || offsets.size() != n + 1 || revptr.size() != n + 1 ||
        components.size() != n || arcs.size() != 4LL * ptr[n] ||
        rev.size() != 2LL * ptr[n] || this->revptr[n] != ptr[n])
      throw std::invalid_argument("Mismatched graph files");
  }
  std::pair<Id, double> snap(double y, double x, double radius,
                             Id min_component) const {
    if (!(std::abs(y) <= 89.9 && std::abs(x) <= 180 && radius > 0 &&
          radius <= 50000))
      throw std::invalid_argument("Invalid coordinates or snapping radius");
    double dy = radius / 110000;
    double dx = dy / std::max(0.01, std::cos((std::abs(y) + dy) * 0.017453293));
    Point q{int32_t(std::round(y * 1e7)), int32_t(std::round(x * 1e7))};
    Id best = invalid;
    double d = radius;
    auto lower = [&](Id tile) {
      return std::lower_bound(points, points + real, tile,
                              [](Point a, Id key) { return a.tile() < key; }) -
             points;
    };
    auto row = [&](double v) {
      return int(std::clamp((v + 90) * 20, 0., 3600.));
    };
    auto col = [&](double v) {
      return int(std::clamp((v + 180) * 20, 0., 7200.));
    };
    for (int lat = row(y - dy); lat <= row(y + dy); lat++) {
      Id begin = lower(lat * 7201 + col(x - dx)),
         end = lower(lat * 7201 + col(x + dx) + 1);
      for (Id u = begin; u < end; u++) {
        if (components[u] < min_component || ptr[u] == ptr[u + 1] ||
            revptr[u] == revptr[u + 1])
          continue;
        double du = distance(q, points[u]);
        if (du >= d)
          continue;
        bool local = false;
        for (Id i = ptr[u]; i < ptr[u + 1]; i++)
          if (edges[i].road >= 2 && !(edges[i].flags & Link)) {
            local = true;
            break;
          }
        if (local) {
          best = u;
          d = du;
        }
      }
    }
    return {best, d};
  }
  // Sum each table over an arc sequence without first building a
  // (number of arcs x number of tables) matrix. The first three columns
  // are total, tolled and assumed-limit km. Match the Python scorer's
  // km conversion and accumulation order even for repeated arcs.
  F64 path_sums(const std::vector<U32> &paths,
                const std::vector<F64> &tables) const {
    std::vector<Coefficients> fields;
    for (const auto &table : tables)
      fields.emplace_back(table);
    const auto columns = 3 + fields.size();
    F64 result({paths.size(), columns});
    auto *row = result.mutable_data();
    for (const auto &path : paths) {
      auto ids = path.unchecked<1>();
      std::fill_n(row, columns, 0.);
      for (py::ssize_t i = 0; i < ids.shape(0); ++i) {
        if (ids(i) >= ptr[n])
          throw std::out_of_range("Bad arc");
        const auto &arc = edges[ids(i)];
        const double km = arc.decimeters * 0.0001;
        row[0] += km;
        if (arc.flags & Toll)
          row[1] += km;
        if (arc.flags & Assumed)
          row[2] += km;
        for (size_t j = 0; j < fields.size(); ++j) {
          auto [per_km, fixed] = fields[j].rates(arc);
          row[j + 3] += per_km * km + fixed;
        }
      }
      row += columns;
    }
    return result;
  }

  // Distances to or from the cheapest reachable source, including access
  // cost at that source. This survey uses full precision, since rounding
  // down an energy debit could overstate the set of drivable roads.
  F64 nearest(const std::vector<std::pair<Id, double>> &sources,
              const F64 &table, bool backwards) const {
    Metric metric(table);
    for (auto [node, access] : sources) {
      check(node);
      if (!std::isfinite(access) || access < 0)
        throw std::invalid_argument("Invalid source cost");
    }
    F64 result(n);
    double *d = result.mutable_data();
    {
      py::gil_scoped_release release;
      std::fill_n(d, n, inf);
      using Element = std::pair<double, Id>;
      std::priority_queue<Element, std::vector<Element>, std::greater<>> heap;
      for (auto [node, access] : sources) {
        if (access < d[node]) {
          d[node] = access;
          heap.emplace(access, node);
        }
      }
      while (!heap.empty()) {
        auto [cost, u] = heap.top();
        heap.pop();
        if (d[u] != cost)
          continue;
        neighbors(u, backwards, [&](Id v, Id arc) {
          const double candidate = cost + metric.weight(edges[arc]);
          if (candidate < d[v]) {
            d[v] = candidate;
            heap.emplace(candidate, v);
          }
        });
      }
    }
    return result;
  }
  // Read-only, independent single-source queries for optional ALT lower
  // bounds. Floor each arc before accumulation so the triangle inequality
  // still holds with respect to the original real-valued metric.
  U32 distances(Id source, const F64 &table, bool backwards, double scale) const {
    check(source);
    Metric metric(table);
    if (!(scale > 0) || !std::isfinite(scale))
      throw std::invalid_argument("Invalid landmark distance scale");
    U32 result(n);
    Id *d = result.mutable_data();
    {
      py::gil_scoped_release release;
      std::fill_n(d, n, invalid);
      using Element = std::pair<Id, Id>;
      std::priority_queue<Element, std::vector<Element>, std::greater<>> heap;
      d[source] = 0;
      heap.emplace(0, source);
      while (!heap.empty()) {
        auto [cost, u] = heap.top();
        heap.pop();
        if (d[u] != cost)
          continue;
        neighbors(u, backwards, [&](Id v, Id arc) {
          double step = metric.weight(edges[arc]) * scale;
          if (step >= invalid)
            return;
          uint64_t candidate = uint64_t(cost) + Id(step);
          if (candidate < d[v]) {
            d[v] = Id(candidate);
            heap.emplace(d[v], v);
          }
        });
      }
    }
    return result;
  }
  py::tuple route(Id start, Id end, const F64 &table, bool astar, double limit,
                  const std::unordered_map<Id, double> &penalty,
                  const LandmarkInput &tables) {
    return search(start, end, Metric(table), astar, limit, penalty, tables);
  }
  // Many short, bounded searches use the same road weights. Validate the
  // metric and compute its geographic lower bound only once per batch.
  py::list bounded_routes(const std::vector<std::pair<Id, Id>> &pairs,
                          const F64 &table, double limit) {
    if (!std::isfinite(limit) || limit < 0)
      throw std::invalid_argument("Invalid route limit");
    Metric metric(table);
    py::list result;
    for (auto [start, end] : pairs)
      result.append(search(start, end, metric, true, limit, {}, {}));
    return result;
  }

private:
  // Balanced bidirectional A*. The lower bound is consistent because each
  // stored length rounds up and every edge costs at least minimum per km.
  py::tuple search(Id start, Id end, const Metric &metric, bool astar,
                   double limit, const std::unordered_map<Id, double> &penalty,
                   const LandmarkInput &tables) {
    check(start);
    check(end);
    // Positive observed delay cannot invalidate the geographic lower bound.
    for (auto [arc, extra] : penalty)
      if (arc >= ptr[n] || !std::isfinite(extra) || extra < 0)
        throw std::invalid_argument("Invalid per-arc penalty");
    front.reset();
    back.reset();
    if (start == end)
      return py::make_tuple(std::vector<Id>{}, 0., 0);
    LandmarkPotential guided(start, end, n, tables);
    bool use_index = astar && !guided.empty() &&
                     guided(start) - guided(end) >=
                         distance(points[start], points[end]) * metric.minimum / 1000;
    auto potential = [&](Id v) {
      if (!astar)
        return 0.;
      if (use_index)
        return guided(v);
      return (distance(points[v], points[end]) -
              distance(points[v], points[start])) *
             metric.minimum / 2000;
    };
    front.push(start, invalid, invalid, 0, potential(start));
    back.push(end, invalid, invalid, 0, -potential(end));
    Id meeting = invalid;
    double best = inf;
    size_t count = 0;
    while (!front.pq.empty() && !back.pq.empty()) {
      if (front.pq.top().key + back.pq.top().key >= best ||
          front.pq.top().key + back.pq.top().key > limit)
        break;
      // Expand the side with fewer settled and discovered nodes.
      bool backwards = front.touched.size() > back.touched.size();
      auto &side = backwards ? back : front;
      auto &other = backwards ? front : back;
      auto [key, u, cost] = side.pq.top();
      side.pq.pop();
      if (cost != side.labels[u].cost)
        continue;
      count++;
      neighbors(u, backwards, [&](Id v, Id arc) {
        double d = cost + metric.weight(edges[arc]);
        if (!penalty.empty()) {
          auto it = penalty.find(arc);
          if (it != penalty.end())
            d += it->second;
        }
        if (d > limit || d >= side.labels[v].cost)
          return;
        side.push(v, u, arc, d, d + (backwards ? -1 : 1) * potential(v));
        auto sum = d + other.cost(v);
        if (sum < best && sum <= limit) {
          best = sum;
          meeting = v;
        }
      });
    }
    std::vector<Id> path;
    if (meeting != invalid) {
      front.trace(meeting, path);
      std::reverse(path.begin(), path.end());
      back.trace(meeting, path);
    }
    return py::make_tuple(path, best, count);
  }

public:
  // Reachability for nonnegative additive energy and an arbitrary number
  // of full charges. The caller supplies energy in mean-demand units.
  void check_range(Id start, Id end, double budget, double initial_debt,
                   const std::vector<std::pair<Id, double>> &stations) const {
    check(start);
    check(end);
    if (!std::isfinite(budget) || budget < 0 || !std::isfinite(initial_debt) ||
        initial_debt < 0)
      throw std::invalid_argument("Invalid range budget");
    for (auto [node, access] : stations) {
      check(node);
      if (!std::isfinite(access) || access < 0)
        throw std::invalid_argument("Invalid station access energy");
    }
  }
  py::tuple energy_path(Id start, Id end, const F64 &table, double budget,
                        double initial_debt,
                        const std::vector<std::pair<Id, double>> &stations,
                        std::optional<size_t> stop_limit) {
    check_range(start, end, budget, initial_debt, stations);
    Metric metric(table);
    auto expand = [&](Id u, bool backwards, auto relax) {
      neighbors(u, backwards, [&](Id v, Id arc) {
        relax(v, arc, metric.weight(edges[arc]));
      });
    };
    return find_range(front, back, start, end, budget, initial_debt, stations,
                      stop_limit, expand)
        .result();
  }
  F64 via(Id start, Id end, const F64 &table, const std::vector<Id> &stations,
          double limit) {
    check(start);
    check(end);
    if (!std::isfinite(limit) || limit < 0)
      throw std::invalid_argument("Invalid station time limit");
    for (Id u : stations)
      check(u);
    Metric metric(table);
    if (!stations.empty()) {
      from_path(metric, {start}, false, limit);
      from_path(metric, {end}, true, limit);
    }
    return through_costs(front, back, stations);
  }
  py::list access(const std::vector<Id> &nodes, const std::vector<Id> &stations,
                  const F64 &table, double budget) {
    Metric metric(table);
    for (auto u : nodes)
      check(u);
    from_path(metric, nodes, false, budget);
    from_path(metric, nodes, true, budget);
    py::list result;
    for (auto v : stations) {
      check(v);
      auto d1 = front.cost(v), d2 = back.cost(v);
      if (d1 > budget || d2 > budget)
        continue;
      std::vector<Id> into, out;
      Id i = front.trace(v, into), j = back.trace(v, out);
      std::reverse(into.begin(), into.end());
      result.append(py::make_tuple(v, i, j, d1 + d2, into, out));
    }
    return result;
  }
  // One bounded Dijkstra expansion connects a fixed endpoint to many
  // stations. A reverse search returns paths in forward driving order.
  py::dict approaches(Id origin, const std::vector<Id> &stations,
                      const F64 &table, double limit, bool backwards) {
    check(origin);
    if (!std::isfinite(limit) || limit < 0)
      throw std::invalid_argument("Invalid approach limit");
    for (auto v : stations)
      check(v);
    py::dict result;
    if (stations.empty())
      return result;
    std::unordered_set<Id> pending(stations.begin(), stations.end());
    from_path(Metric(table), {origin}, backwards, limit, &pending);
    const Side &side = backwards ? back : front;
    for (auto v : stations) {
      if (side.cost(v) > limit)
        continue;
      std::vector<Id> path;
      side.trace(v, path);
      if (!backwards)
        std::reverse(path.begin(), path.end());
      result[py::int_(v)] = py::cast(path);
    }
    return result;
  }
};
#include "shortcuts.hpp"

PYBIND11_MODULE(_evroads, m) {
  py::class_<Graph>(m, "Graph")
      .def(py::init<I32, U32, U32, U32, U32, U32, Id>())
      .def("route", &Graph::route, py::arg("start"), py::arg("end"),
           py::arg("table"), py::arg("astar"), py::arg("limit"),
           py::arg("penalty"), py::arg("landmarks") = LandmarkInput{})
      .def("bounded_routes", &Graph::bounded_routes)
      .def("path_sums", &Graph::path_sums)
      .def("distances", &Graph::distances)
      .def("nearest", &Graph::nearest)
      .def("energy_path", &Graph::energy_path)
      .def("via", &Graph::via)
      .def("access", &Graph::access)
      .def("approaches", &Graph::approaches, py::arg("origin"),
           py::arg("stations"), py::arg("table"), py::arg("limit"),
           py::arg("backwards") = false)
      .def("snap", &Graph::snap);
  py::class_<Shortcuts>(m, "Shortcuts")
      .def_static("partition", &Shortcuts::partition)
      .def(py::init<Graph &, U32, U32, U32>(), py::keep_alive<1, 2>())
      .def("route", &Shortcuts::route)
      .def("energy_path", &Shortcuts::energy_path)
      .def("via", &Shortcuts::via)
      .def("connections", &Shortcuts::connections)
      .def("weights", &Shortcuts::weights);
}
