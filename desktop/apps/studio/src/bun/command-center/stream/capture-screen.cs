using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Windows.Forms;

class CaptureScreen
{
    static int Main(string[] args)
    {
        if (args.Length < 1)
        {
            Console.Error.WriteLine("usage: capture <out.jpg> [scale] [quality]");
            return 2;
        }
        string outPath = args[0];
        double scale = args.Length >= 2 ? double.Parse(args[1]) : 0.5;
        long quality = args.Length >= 3 ? long.Parse(args[2]) : 70;

        try
        {
            var bounds = Screen.PrimaryScreen.Bounds;
            using (var bmp = new Bitmap(bounds.Width, bounds.Height))
            {
                using (var g = Graphics.FromImage(bmp))
                {
                    g.CopyFromScreen(bounds.Location, Point.Empty, bounds.Size);
                }
                int w = Math.Max(1, (int)(bounds.Width * scale));
                int h = Math.Max(1, (int)(bounds.Height * scale));
                using (var small = new Bitmap(w, h))
                {
                    using (var g2 = Graphics.FromImage(small))
                    {
                        g2.DrawImage(bmp, 0, 0, w, h);
                    }
                    var codec = GetJpegCodec();
                    if (codec == null) { Console.Error.WriteLine("no jpeg codec"); return 3; }
                    var ep = new EncoderParameters(1);
                    ep.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, quality);
                    small.Save(outPath, codec, ep);
                }
            }
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }

    static ImageCodecInfo GetJpegCodec()
    {
        foreach (var c in ImageCodecInfo.GetImageEncoders())
        {
            if (c.MimeType == "image/jpeg") return c;
        }
        return null;
    }
}