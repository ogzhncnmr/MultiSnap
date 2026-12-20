<p align="center">
  <img src="assets/icons/MultiSnap-Tile-128.png" width="96" alt="MultiSnap Logo" />
</p>

<h1 align="center">MultiSnap</h1>

<p align="center">
  Windows 10/11 ve çift monitör kurulumları için sessiz, hafif, DPI uyumlu <strong>çoklu ekran görüntüsü</strong> ve <strong>tek Ctrl+V ile toplu yapıştırma</strong> aracı.
</p>

<p align="center">
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6" />
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%2B-3776AB" />
  <img alt="License" src="https://img.shields.io/badge/license-MIT-green" />
</p>

<p align="center">
  <img src="assets/Overlay.png" width="760" alt="MultiSnap arayüz önizlemesi" />
</p>

> **English:** MultiSnap is a lightweight Windows screenshot tool. Select several screen regions in one go (multi-monitor, per-monitor DPI aware), then paste all of them into any app with a single `Ctrl+V`. It includes a dark gallery UI, an encrypted hidden vault, and browser-based e-mail drafts. The UI is in Turkish.

---

## Özellikler

- **Çoklu bölge seçimi:** Ekran kapanmadan art arda birden fazla bölge seçersiniz. Her seçimin üstünde sıra numarası görünür ve görüntü anında `Ekran Görüntüleri\YYYY-AA-GG_SS-DD-SN\01.png, 02.png…` olarak kaydedilir.
- **Tek `Ctrl + V` ile toplu yapıştırma:** Yakalama bitince `01.png` panoya konur. Hedef uygulamada bir kez `Ctrl + V` yaptığınızda kalan görseller sırayla otomatik yapıştırılır. Arada başka bir şey kopyalarsanız kuyruk kendini iptal eder.
- **Çift monitör ve Per-Monitor DPI Aware V2:** Negatif koordinatlı ve farklı ölçekli monitörlerde piksel hassasiyetinde yakalama. Ekran `mss` ile önceden dondurulur; karartma, çizgi ve numara rozetleri PNG'ye sızmaz.
- **Galeri:** Oturumları önizleme, yeniden adlandırma (çift tık veya sağ tık), toplu kopyalama, dışa aktarma, boyutlandırma ve silme. Görselleri sürükleyerek oturumlar arasında taşıyabilirsiniz.
- **Gizli kasa:** Seçtiğiniz görselleri parola ile şifreleyip gizli bir klasörde saklar (ayrıntılar için [Güvenlik notu](#güvenlik-notu)).
- **E-posta:** Seçili görselleri Gmail, Outlook.com, Microsoft 365 veya masaüstü e-posta istemcisiyle yeni bir iletiye ekler. Otomatik gönderim yapmaz.
- **Global kısayollar:** Win32 `RegisterHotKey` ile **`Win + Shift + F`** (ana) ve **`Ctrl + Alt + F`** (yedek). Ayarlardan değiştirilebilir.
- **Sessiz arka plan çalışması:** Sistem tepsisinde çalışır. Tek örnek kilidi sayesinde ikinci kopya açılmaz; tekrar başlatırsanız mevcut pencere öne gelir.

---

## Kurulum

### Gereksinimler

- Windows 10 / 11 (64 bit)
- Python 3.10 veya üstü

### Adımlar

```bash
git clone https://github.com/ogzhncnmr/MultiSnap.git
cd MultiSnap
pip install -r requirements.txt
```

## Çalıştırma

```bash
# Arayüzü (galeri ve ayarlar) açarak başlat
pythonw MultiSnap.pyw

# Arka planda penceresiz başlat
pythonw MultiSnap.pyw --hidden
```

Windows'ta `MultiSnap.bat` dosyasına çift tıklayarak da başlatabilirsiniz.

### Kullanım

1. **`Win + Shift + F`** (veya `Ctrl + Alt + F`) tuşlarına basın.
2. Fareyle sürükleyerek bir veya birden fazla bölge seçin.
3. İşiniz bitince **`ESC`** veya **sağ tık** ile çıkın.
4. Hedef uygulamada **bir kez `Ctrl + V`** yapın; tüm görseller sırayla eklenir.

### Windows başlangıcında çalıştırma

Ayarlar sekmesindeki **"Bilgisayar açıldığında arka planda otomatik başlat"** seçeneği başlangıç kısayolunu sizin için oluşturur veya kaldırır.

### E-posta ile gönderme

E-posta düğmesi varsayılan olarak tarayıcıda Gmail taslağı açar. Ayarlar → E-posta hizmeti bölümünden Outlook.com, Microsoft 365 veya Masaüstü seçilebilir.

- Web posta için önce tarayıcıda oturum açın ve taslak açılırken sekmeyi önde tutun.
- MultiSnap, Windows erişilebilirlik arayüzü (`uiautomation`) ile ileti gövdesini bulur ve görselleri sırayla yapıştırır.
- Taslak 25 saniye içinde bulunamazsa görselleri galeriden kopyalayıp iletiye `Ctrl + V` ile yapıştırabilirsiniz.

---

## Tek dosya `.exe` derleme

```powershell
pip install pyinstaller
.\build_exe.ps1
```

Çıktı: `dist\MultiSnap.exe`. Betik, çalışan bir MultiSnap süreci varsa derlemeden önce onu kapatır.

---

## Güvenlik notu

Kasa, ekran görüntülerini aynı bilgisayarı kullanan kişilerden saklamak için tasarlanmıştır.

**Nasıl çalışır:**
- Parolanızdan PBKDF2-HMAC-SHA256 (600.000 tur, rastgele 16 bayt tuz) ile iki ayrı anahtar türetilir: biri şifreleme, biri doğrulama için.
- Her dosya rastgele bir nonce ile HMAC-SHA256 sayaç kipi akış şifresiyle şifrelenir ve Encrypt-then-MAC ile doğrulanır. Değiştirilmiş veya bozuk dosyalar açılmaz.
- Parola en az 8 karakter olmalıdır ve hiçbir zaman diske yazılmaz.
- Eski sürümle oluşturulmuş kasalar 200.000 turla açılmaya devam eder; parolanızı değiştirdiğinizde kasa otomatik olarak 600.000 tura yükseltilir.

**Bilmeniz gerekenler:**
- Şifreleme yalnızca Python standart kütüphanesiyle yazılmıştır ve **bağımsız bir güvenlik denetiminden geçmemiştir**.
- Klasör adları ve görsellerin orijinal dosya adları şifrelenmez; yalnızca görsel içerikleri şifrelenir.
- Bir görseli düzenlemek veya panoya kopyalamak için çözülmüş kopya geçici olarak `%TEMP%\multisnap_vault_tmp` klasörüne yazılır. Bu kopyalar kasa kilitlenince, uygulama kapanınca ve (uygulama çökerse) bir sonraki açılışta silinir.
- Bir görseli kasaya taşıdığınızda asıl dosya normal şekilde silinir. Diskten güvenli silme yapılmaz, bu nedenle özel kurtarma araçlarıyla geri getirilebilir.
- Parolanızı unutursanız kasadaki dosyalar kurtarılamaz.

Bir güvenlik açığı bulursanız lütfen herkese açık bir issue yerine depo sahibiyle doğrudan iletişime geçin.

---

## Proje yapısı

```text
MultiSnap/
├── MultiSnap.pyw        # Ana uygulama: yakalama, galeri, ayarlar, tepsi simgesi
├── vault.py             # Şifreli gizli kasa
├── webmail.py           # Tarayıcıda e-posta taslağına yapıştırma
├── MultiSnap.bat        # Çift tıkla başlatma
├── build_exe.ps1        # PyInstaller ile .exe derleme
├── requirements.txt     # Python bağımlılıkları
├── assets/
│   ├── Overlay.png      # README görseli
│   └── icons/           # .ico, .svg ve PNG simgeler
└── Ekran Görüntüleri/   # Yakalama oturumları ve kasa (git dışında)
```

Yerel ayarlar `config.json` dosyasında, günlükler `%TEMP%\multisnap.log` dosyasında tutulur. Her ikisi de depoya eklenmez.

---

## Katkıda bulunma

Hata bildirimleri ve pull request'ler memnuniyetle karşılanır.

1. Depoyu fork'layın ve yeni bir dal açın.
2. Değişikliğinizi yapın; uygulamayı çalıştırıp yakalama, galeri ve yapıştırma akışını deneyin.
3. Neyi neden değiştirdiğinizi açıklayan bir pull request gönderin.

## Lisans

[MIT](LICENSE)
