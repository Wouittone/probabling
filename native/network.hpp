#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace roads {
using Id = uint32_t;
constexpr Id invalid = UINT32_MAX;
struct Point {
  int32_t lat, lon; // OSM decimicrodegrees
  double y() const { return lat * 1e-7; }
  double x() const { return lon * 1e-7; }
  Id tile() const {
    return Id((int64_t(lat) + 900000000) / 500000) * 7201 +
           Id((int64_t(lon) + 1800000000) / 500000);
  }
};
inline double distance(Point a, Point b) {
  constexpr double rad = 3.141592653589793 / 180.0;
  double dlat = (b.y() - a.y()) * rad, dlon = (b.x() - a.x()) * rad;
  double h = std::pow(std::sin(dlat * 0.5), 2) +
             std::cos(a.y() * rad) * std::cos(b.y() * rad) *
                 std::pow(std::sin(dlon * 0.5), 2);
  return 12742000 * std::asin(std::sqrt(std::min(1.0, h)));
}
enum Flags : uint8_t {
  Assumed = 1,
  Toll = 2,
  Signal = 4,
  Local = 8,
  Link = 16
};
struct Arc {
  Id head;
  uint32_t decimeters, way;
  uint8_t road, speed, flags;
  int8_t grade; // per mille, zero before terrain enrichment
};
static_assert(sizeof(Arc) == 16 && sizeof(Point) == 8);
template <class T>
void save(const std::string &name, const std::vector<T> &data) {
  std::ofstream file(name, std::ios::binary);
  file.exceptions(std::ios::badbit | std::ios::failbit);
  file.write(reinterpret_cast<const char *>(data.data()),
             sizeof(T) * data.size());
  file.close();
}
} // namespace roads
