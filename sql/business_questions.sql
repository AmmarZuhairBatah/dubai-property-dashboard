-- Five business questions on Dubai residential sales (DLD open data, 2023+).
-- Table `sales` = data/sales.parquet. Each query starts with a "-- name:" line.

-- name: Q1 How have prices per sq m moved each year, flats vs villas?
SELECT year(sale_date)                    AS year,
       property_type,
       count(*)                           AS sales,
       round(median(price_per_sqm))       AS median_aed_per_sqm,
       round(median(price_aed) / 1e6, 2)  AS median_price_m_aed
FROM sales
GROUP BY 1, 2
ORDER BY 1, 2;

-- name: Q2 Which 10 areas had the most sales in 2025, and what did they cost?
SELECT area,
       count(*)                                         AS sales_2025,
       round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS pct_of_all_2025,
       round(median(price_per_sqm))                     AS median_aed_per_sqm
FROM sales
WHERE year(sale_date) = 2025
GROUP BY area
ORDER BY sales_2025 DESC
LIMIT 10;

-- name: Q3 Which areas rose fastest in price per sq m from 2023 to 2025? (areas with 300+ sales in both years)
WITH y AS (
    SELECT area, year(sale_date) AS year, count(*) AS n, median(price_per_sqm) AS med
    FROM sales
    WHERE year(sale_date) IN (2023, 2025)
    GROUP BY 1, 2
)
SELECT a.area,
       round(a.med)                          AS aed_per_sqm_2023,
       round(b.med)                          AS aed_per_sqm_2025,
       round(100 * (b.med / a.med - 1), 1)   AS change_pct
FROM y a JOIN y b ON a.area = b.area AND a.year = 2023 AND b.year = 2025
WHERE a.n >= 300 AND b.n >= 300
ORDER BY change_pct DESC
LIMIT 10;

-- name: Q4 How big is off-plan, and is it priced differently from ready homes?
SELECT year(sale_date)                                     AS year,
       registration,
       count(*)                                            AS sales,
       round(100.0 * count(*) / sum(count(*)) OVER (PARTITION BY year(sale_date)), 1) AS pct_of_year,
       round(median(price_per_sqm))                        AS median_aed_per_sqm
FROM sales
GROUP BY 1, 2
ORDER BY 1, 2;

-- name: Q5 What does each flat size (bedrooms) cost in 2025?
SELECT coalesce(rooms, 'Unknown')            AS rooms,
       count(*)                              AS sales_2025,
       round(median(price_aed) / 1e6, 2)     AS median_price_m_aed,
       round(median(size_sqm))               AS median_size_sqm,
       round(median(price_per_sqm))          AS median_aed_per_sqm
FROM sales
WHERE year(sale_date) = 2025 AND property_type = 'Flat'
GROUP BY 1
HAVING count(*) >= 100
ORDER BY median_price_m_aed;
