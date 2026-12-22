# نسخة السحابة (Supabase) — إيه اللي على النت وإيه اللي في المحل

## القاعدة اللي بتحكم كل حاجة
الفيشات على شبكة المحل، و**Supabase مش بيقدر يوصلها**. عشان كده فيه **رانر محلي** صغير على اللاب أو الراسبيري باي،
شغلته اتنين بس: ينفّذ أوامر التشغيل/الإيقاف، ويمسك العدّاد محليًا عشان الكهرباء تقطع في وقتها لو النت قطع.

| الحاجة | فين |
| --- | --- |
| شاشة العرض (7 كروت، أزرار، عدّاد، أحمر 5 دقايق، فاتورة) | سحابة — صفحة ثابتة على GitHub Pages |
| تسجيل دخول صاحب المحل | Supabase Auth (إيميل + باسورد) |
| الأجهزة والأسعار والجلسات والتقارير | Supabase (Postgres + RLS) |
| أوامر on/off | جدول `commands` في Supabase |
| تنفيذ الأمر على الفيشة | الرانر المحلي |
| قطع الكهرباء عند انتهاء الوقت | الرانر المحلي (كاش محلي، شغال بدون نت) |
| النسخة القديمة اللي على Flask | لسه في الريبو كنسخة بديلة (fallback) |

## 1) SQL
شغّل `supabase/schema_cloud.sql` في **SQL Editor** بتاع المشروع.
بيعمل: `shops`, `shop_members`, `screens`, `sessions`, `commands`, `screen_state`,
ودالتين `start_session()` و`stop_session()`، وسياسات RLS إن كل محل يشوف بياناته بس.

> مينفعش يتعارض مع متجر Solo: كل الجداول بأسماء جديدة (`screens`, `sessions`, `commands`, ...)
> ومربوطة بـ `shop_id`، فلو حابب تستخدم نفس المشروع حطها في **schema اسمه `ps`** بدل `public`
> (استبدل `public.` بـ `ps.` في الملف وأضف `ps` في Exposed schemas).

## 2) بعد ما تعمل المستخدم
```sql
insert into public.shops (name) values ('بلايستيشن فايف') returning id;
insert into public.shop_members (shop_id, user_id) values ('<SHOP_ID>', '<USER_ID>');
insert into public.screens (shop_id, num, name, tier, price_per_hour) values
  ('<SHOP_ID>', 1, 'جهاز 1', 'PS5', 30), ... لحد 7;
```

## 3) الصفحة
`cloud/index.html` — عدّل 3 قيم فوق في الـ`<script>`:
```js
var SUPABASE_URL = "https://<project>.supabase.co";
var SUPABASE_ANON_KEY = "<anon key>";
var SHOP_ID = "<shop uuid>";
```
وارفعها على GitHub Pages (نفس الـworkflow بتاع `demo/`، غيّر المسار لـ`cloud` أو انسخها جوّه `demo/`).

## 4) الرانر المحلي
`runner/config.json` (متحطش في جيت هب):
```json
{
  "supabase_url": "https://<project>.supabase.co",
  "service_key": "<service_role key>",
  "shop_id": "<shop uuid>",
  "driver": "sim",
  "screens": [{"num":1,"name":"جهاز 1","tier":"PS5","price_per_hour":30,"plug_ip":"192.168.1.101"}]
}
```
```bash
python3 runner/supabase_runner.py --config runner/config.json
```

## 5) الأمان
- `anon key` في الصفحة عادي — RLS هو اللي بيمنع أي حد يشوف محل تاني.
- `service_role key` على الرانر بس، ومينفعش يتحط في الصفحة ولا في جيت هب.
- الصفحة مبتقدرش تعدّل حالة الأمر ولا تقرا `screen_state` غير بالقراءة.


---

## القيم الفعلية للمشروع اللي اتعمل

- **المشروع:** `ps-shop` — ref: `xvwrwvlrmmpuirvzzyoh` — المنطقة: `eu-central-1` (Frankfurt) — خطة Free.
- **Organization:** Solo (`rkspszhwyfelenovrjmf`).
- **shop_id:** `3624419b-b6f7-4f21-b6f9-9b73c94861f7`.
- **الصفحة:** https://xboad514725-eng.github.io/ps-shop/cloud/
- **اسم المستخدم:** `admin` — الباسورد اللي اتفق عليه، وبيتغير من شريط التنبيه اللي بيطلع بعد الدخول.
- **الرانر:** `runner/config.json` فيه `service_role key` — الملف ده **ميتنشرش** ولا يتحط في جيت هب (موجود في `.gitignore`).
