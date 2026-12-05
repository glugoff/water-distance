# По воде

История версий: [CHANGELOG.md](CHANGELOG.md). Текущая версия указана в справке на карте и в `package.json`.

Карта для оценки расстояний по рекам и водохранилищам. Текущий атлас покрывает Волгу, Каму и их притоки. Он считает длину по водной сети OpenStreetMap, не проверяет судоходность и не строит переходы через сушу.

- Браузерный интерфейс: Leaflet и TypeScript.
- Веб-шлюз: Go, один расчёт за раз по умолчанию.
- Маршрутизация: подготовленный атлас SQLite, Python/GEOS и Go-индекс поиска.
- Данные атласа поставляются отдельным архивом. Репозиторий не содержит VPS-настроек, секретов, исходного OSM-выгруза или рабочих баз.

[Деплой, перенос и откат](deploy/README.md). Для сборки интерфейса: `npm ci` и `npm run build`. Для проверки шлюза: `go test ./cmd/water-distance`. Экспорт бинарного индекса и подготовка атласа находятся в `experiments/whole-basin/`.

Данные карты: © [участники OpenStreetMap](https://www.openstreetmap.org/copyright), [Geofabrik](https://download.geofabrik.de/russia.html). Границы водосборов: [HydroBASINS](https://www.hydrosheds.org/products/hydrobasins).
