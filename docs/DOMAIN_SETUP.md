# تنظیم دامنهٔ ثابت Mini App — faramarzky.loc.cc

`faramarzky.loc.cc` فعلاً رزرو شده ولی **هیچ رکورد A/CNAME عمومی ندارد**، بنابراین Telegram Mini App از آن باز نخواهد شد تا زمانی که دامنه به یک سرویس HTTPS متصل شود. `cloudflared quick tunnel` نمیتواند hostname سفارشی بدهد.

## گزینهٔ پیشنهادی (رایگان): Cloudflare + Named Tunnel

1. در **dash.cloudflare.com** حساب رایگان بساز و گزینهٔ **Add a site** را بزن.
2. دامنهٔ `faramarzky.loc.cc` را وارد کن → Cloudflare DNSها را پیشنهاد میدهد.
3. در **yunamo.com** وارد پنل دامنه شو → **Custom nameservers** را انتخاب و دو NSای که Cloudflare داد را وارد کن.
4. صبر کن تا وضعیت دامنه در Cloudflare **Active** شود (چند دقیقه تا چند ساعت).
5. در ترمینال:
   ```powershell
   cloudflared tunnel login
   cloudflared tunnel create agenttg
   cloudflared tunnel route dns agenttg faramarzky.loc.cc
   ```
6. فایل `%USERPROFILE%\.cloudflared\config.yml`:
   ```yaml
   tunnel: <TUNNEL_UUID>
   credentials-file: C:\Users\g\.cloudflared\<TUNNEL_UUID>.json
   ingress:
     - hostname: faramarzky.loc.cc
       service: http://127.0.0.1:8766
     - service: http_status:404
   ```
7. اجرا:
   ```powershell
   cloudflared tunnel run agenttg
   ```
8. تست: `https://faramarzky.loc.cc` باید صفحهٔ Mini App را نشان دهد. سپس ربات منو را به همان آدرس تنظیم میکند (از قبل تنظیم شده است).

## نکات

- watchdog ما دامنهٔ `faramarzky.loc.cc` را **پیشتر مینویسد** و با quick tunnel جایگزین نمیکند.
- تا قبل از Active شدن دامنه، ربات و چت و تمام ابزارها سالماند؛ فقط Mini App از طریق دامنه دردسترس نیست.
- گزینهٔ پولی جایگزین: Pinggy/LocalCan/ngrok با CNAME — نیاز به پرداخت و DNS فقط.
